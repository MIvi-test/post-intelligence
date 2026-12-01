"""The assistant assembles evidence with the same permissions as the application."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
import math
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from backend.resources.service import charge_snapshot
from demo.financial_screen import build_financial_screen
from demo.home_rollup import charge_drivers
from demo.office_energy import period_date
from demo.simulation_lab import compare_crews

MODEL_VERSION = "pei-copilot/3"
TOPICS = {
    "attention": "Риски по отделениям",
    "anomaly": "Перерасход и аномалии",
    "portfolio": "Портфель экономии",
    "forecast": "Прогноз отказов",
    "staffing": "Численность бригад",
    "works": "История работ",
    "passport": "Паспорт отделения",
    "charges": "Начисления за ресурсы",
    "consumption": "Сравнение потребления",
    "loss_ranking": "Вклад отделений в перерасход",
    "knowledge": "Методики и документация",
    "incidents": "Срочные инциденты и стоимость задержки",
    "modernization": "Эффект замены оборудования",
    "weather": "Погода и градусо-дни",
}
RESOURCES = {
    "electricity": ("электр", "квт"),
    "heat": ("тепл", "отоплен", "гкал"),
    "water": ("вод", "утеч"),
    "gas": ("газ",),
}


_CONTEXT_FIELDS = {
    "attention": {"office_id", "region_id", "as_of"},
    "anomaly": {"office_id", "resource", "start", "end"},
    "portfolio": {"office_id", "budget_rub", "horizon_months"},
    "forecast": {"office_id", "as_of"},
    "staffing": {"arrival_rate", "crews"},
    "works": {"office_id", "start", "end"},
    "passport": {"office_id"},
    "charges": {"office_id", "resource", "start", "end"},
    "consumption": {"office_id", "resource", "start", "end"},
    "loss_ranking": {"office_id", "resource", "start", "end"},
    "knowledge": set(),
    "incidents": {"office_id"},
    "modernization": {"office_id", "as_of", "asset_id", "replacement_date"},
    "weather": {"office_id", "start", "end"},
}
_MONEY_QUESTION = re.compile(r"в рублях|стоимост|сколько (?:это )?(?:в деньгах|стоит|стоила|стоил|будет стоить)|денежн")
_FOLLOW_UP = re.compile(r"^(?:а|и|тогда|теперь|а если)\b|\b(?:это|этот|эта|этому|что насчёт)\b")


def _read_context(raw):
    if raw is None:
        return None, {}
    if not isinstance(raw, dict) or raw.keys() != {"topic", "parameters"}:
        raise ValueError("Контекст помощника должен содержать тему и параметры.")
    topic, params = raw["topic"], raw["parameters"]
    if (not isinstance(topic, str) or topic not in _CONTEXT_FIELDS
            or not isinstance(params, dict) or not params.keys() <= _CONTEXT_FIELDS[topic]):
        raise ValueError("Неизвестная тема или параметры контекста помощника.")
    for value in params.values():
        if isinstance(value, str) and 0 < len(value) <= 100:
            continue
        if type(value) is int and abs(value) <= 1_000_000_000:
            continue
        if type(value) is float and math.isfinite(value) and abs(value) <= 1_000_000_000:
            continue
        raise ValueError("Некорректное значение параметра контекста помощника.")
    return topic, params


def _mentioned_office(question, default_prefix):
    match = re.search(r"(?:(\bdemo-ops-|\bv2-ops-)|\bопс\s*(?:№\s*)?)([0-9]{1,4})\b", question)
    if not match:
        return None
    return f"{(match[1] or default_prefix).upper()}{int(match[2]):04d}"


def _resource(question):
    return next((key for key, words in RESOURCES.items()
                 if any(re.search(r"\b" + word, question) for word in words)), None)


def _budget(question):
    match = re.search(r"(?<![\d.,])([0-9]+(?:[ \u00a0][0-9]{3})*(?:[.,][0-9]{1,2})?)\s*(?:(млн|миллион\w*|тыс\.?|тысяч\w*)\s*)?(?:₽|руб\w*)", question)
    if not match:
        return None
    amount = Decimal(re.sub(r"\s", "", match[1]).replace(",", "."))
    if match[2]:
        amount *= 1_000_000 if match[2].startswith(("млн", "миллион")) else 1000
    return format(amount, "f")


def _arrival(question):
    match = re.search(r"(?<![\d.,])([0-9]{1,4}(?:[.,][0-9]{1,3})?)\s*заяв", question)
    return float(match[1].replace(",", ".")) if match else None


def _requested_days(question):
    if re.search(r"за (?:последнюю )?неделю", question):
        return 7
    match = re.search(r"за (?:последни\w+ )?([0-9]{1,3})\s*(?:день|дня|дней)\b", question)
    if match:
        days = int(match[1])
        if not 1 <= days <= 366:
            raise ValueError("Укажите от 1 до 366 дней.")
        return days
    return None


def _text_parameters(topic, question, default_prefix, *, original=None):
    values = {"office_id": _mentioned_office(question, default_prefix)}
    if topic in {"anomaly", "charges", "consumption", "loss_ranking"}:
        values["resource"] = _resource(question)
    if topic == "portfolio":
        values["budget_rub"] = _budget(question)
        match = re.search(r"(?:за|на) ([0-9]{1,2})\s*месяц", question)
        if match:
            values["horizon_months"] = int(match[1])
    if topic == "staffing":
        values["arrival_rate"] = _arrival(question)
    if topic == "modernization":
        asset = re.search(r"позици[яию]\s+([a-z0-9_][a-z0-9_./-]{0,99})", original or question, re.IGNORECASE)
        replacement = re.search(r"\b([0-9]{4}-[0-9]{2}-[0-9]{2})\b", question)
        values.update(asset_id=asset[1] if asset else None,
                      replacement_date=replacement[1] if replacement else None)
    return {key: value for key, value in values.items() if value is not None}


_TOPIC_PATTERNS = (
    ("weather", r"погод|температур|градусо.дн|\bhdd\b|\bcdd\b"),
    ("modernization", r"модернизац|замен\w* оборудование|замен\w* позиции"),
    ("incidents", r"инцидент|авари|срочн.*ремонт|стоимост.*отсроч|стоит.*отсроч"),
    ("knowledge", r"документаци|методик|правил\w* расч[её]та|как (?:считаетс|рассчитываетс|устроен)"),
    ("loss_ranking", r"(?:вклад|топ|десять|рейтинг|наибольш).*перерасход|перерасход.*(?:топ|лидер|рейтин)"),
    ("passport", r"паспорт|график работы|адрес отделения|часовой пояс"),
    ("charges", r"начислени|квитанци|сч[её]т за|(?:вырос|рост|измени).*расход.*(?:электр|тепл|вод|газ)"),
    ("consumption", r"сравн.*(потреблен|расход)|сколько.*(потребл|израсход|потратил)"),
    ("portfolio", r"бюджет|портфел|окупаем|мероприят|инвестиц|экономи"),
    ("staffing", r"бригад|поток заяв|очеред[ьи]"),
    ("works", r"повтор\w+.*ремонт|работ\w+.*(выполн|провед)|ремонт|истори\w+ работ"),
    ("anomaly", r"аномали|перерасход|отклонени|утечк|потреблен|тратит|расход"),
    ("forecast", r"прогноз|отказ|вейбулл|через год|оборудован"),
    ("attention", r"риск|внимани|ранжир|карт[аеуы]|приоритет|проблем"),
)


def _topic(question):
    return next((topic for topic, pattern in _TOPIC_PATTERNS if re.search(pattern, question)), None)


def research_plan(payload):
    """Split explicitly combined requests into a bounded list of domain queries."""
    question = payload.get("question")
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 400:
        raise ValueError("Введите вопрос длиной от 1 до 400 символов.")
    selected = payload.get("topic", "auto")
    if not isinstance(selected, str) or selected not in ("auto", *TOPICS):
        raise ValueError("Выберите тему из списка.")
    if selected != "auto":
        return [(selected, question)]
    clauses = re.split(r"[;?]|\b(?:а также|затем)\b|\s+и\s+(?=(?:покажи|проверь|оцени|рассчитай|сравни|сколько)\b)",
                       question, flags=re.IGNORECASE)
    tools = {}
    for clause in clauses:
        if topic := _topic(clause.casefold()):
            tools.setdefault(topic, clause.strip())
    if len(tools) < 2:
        return [(None, question)]
    return list(tools.items())[:3]


def _date(value):
    if not isinstance(value, str):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.")
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.") from None
    if value != result.isoformat():
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.")
    return result


def _url(path, **params):
    return path + ("?" + urlencode(params) if params else "")


def _source(label, href, dataset_id=None, version=None, **period):
    return {"label": label, "href": href, "dataset_id": dataset_id, "version": version, "period": period}


def may_use_model_planner(payload):
    return (payload.get("topic", "auto") == "auto" and not payload.get("context")
            and _topic(payload["question"].casefold()) is None)


class Answer:
    def __init__(self, topic, question):
        self.question = question
        self.focus = None
        self.data = {
            "topic": topic, "summary": "", "facts": [], "hypotheses": [],
            "recommendations": [], "missing_data": [], "model_version": MODEL_VERSION,
            "mode": "template", "context": None,
        }

    def remember(self, **parameters):
        self.data["context"] = {
            "topic": self.data["topic"],
            "parameters": {key: value for key, value in parameters.items() if value is not None},
        }

    def prioritize_money(self):
        money = [fact["evidence_id"] for fact in self.data["facts"]
                 if fact["unit"] and fact["unit"].startswith("₽") and fact["value"] is not None]
        if not money:
            self.missing("Денежная оценка для выбранного расчёта.")
        elif "horizon_net_effect_rub" in money:
            money.remove("horizon_net_effect_rub")
            money.insert(0, "horizon_net_effect_rub")
        self.focus = money[:3]

    def fact(self, evidence_id, label, value, unit, source, *, office_id=None):
        self.data["facts"].append({
            "evidence_id": evidence_id, "label": label, "value": value, "unit": unit,
            "source": source, "office_id": office_id,
        })

    def recommendation(self, action, evidence_id, *constraints):
        self.data["recommendations"].append({
            "action": action, "calculation_id": evidence_id, "constraints": list(constraints),
        })

    def missing(self, text):
        if text not in self.data["missing_data"]:
            self.data["missing_data"].append(text)


def merge_evidence(primary, additional):
    def priced(answer):
        return any(fact["value"] is not None and (fact["unit"] or "").startswith("₽")
                   for fact in answer.data["facts"])

    initial_priced = priced(primary)
    context = primary.data["context"]
    for reply in additional:
        data = reply.data
        if data["facts"]:
            primary.data["summary"] += "\n\n" + data["summary"]
        prefix = f"{data['topic']}:"
        primary.data["facts"].extend({**fact, "evidence_id": prefix + fact["evidence_id"]} for fact in data["facts"])
        primary.data["hypotheses"].extend({
            **item, "support": [prefix + key for key in item["support"]],
            "contradictions": [prefix + key for key in item["contradictions"]],
        } for item in data["hypotheses"])
        primary.data["recommendations"].extend({
            **item, "calculation_id": prefix + item["calculation_id"],
        } for item in data["recommendations"])
        for item in data["missing_data"]:
            primary.missing(item)
        if not initial_priced and priced(reply) and data["context"]:
            context = data["context"]
            initial_priced = True
    primary.data["context"] = context
    return primary


def related_questions(answer):
    context = answer.data["context"] or {}
    fields = context.get("parameters", {})
    topics = []
    units = {fact["unit"] for fact in answer.data["facts"] if fact["value"] is not None}
    if any(unit and unit.startswith("₽") for unit in units):
        topics.append("А сколько это стоит?")
    if context.get("topic") == "anomaly" and "start" in fields and "end" in fields:
        topics.append("А за последнюю неделю?")
    if context.get("topic") == "incidents" and any(unit == "₽/ч" for unit in units):
        topics.append("Какие ставки потерь указаны в инцидентах?")
    return topics


@dataclass
class LossRanking:
    answer: Answer
    inputs: tuple

    def calculate(self, archive, load_costs):
        points, resource, start, end = self.inputs
        report = build_financial_screen(archive, points, resource, start, end, (), load_costs=load_costs)
        params = dict(resource=resource, start=start.isoformat(), end=end.isoformat())
        if len(points) == 1:
            params["office_id"] = points[0]["id"]
        href = _url("/financial", **params)
        self.answer.remember(**params)
        self.answer.data["summary"] = "Рейтинг по оценённым потерям в обнаруженных эпизодах за выбранный период."
        marks = report["assessment"]
        source = _source("Финансы сети", href, report["source"]["dataset_id"], report["model_version"],
                         start=params["start"], end_exclusive=params["end"])
        self.answer.fact("known-network-loss", "Оценённые потери в эпизодах",
                         marks["known_subtotal_rub"], "₽", source)
        self.answer.fact("comparable-days", "Сопоставимые ОПС-дни по ресурсам", marks["comparable_days"],
                         "ОПС-дней", source)
        self.answer.fact("eligible-days", "Применимые ОПС-дни по ресурсам", marks["applicable_days"],
                         "ОПС-дней", source)
        amounts = {}
        for row in report["offices"]:
            subtotal = row["assessment"]["known_subtotal_rub"]
            if subtotal is not None and subtotal > 0:
                amounts[row["id"]] = amounts.get(row["id"], Decimal(0)) + subtotal
        ranked = sorted(amounts, key=lambda key: (-amounts[key], key))[:10]
        for number, office_id in enumerate(ranked, 1):
            office_source = {**source, "href": _url("/financial", **{**params, "office_id": office_id})}
            self.answer.fact(f"office-loss-{number}", "Оценённые потери по отделению",
                             amounts[office_id], "₽", office_source, office_id=office_id)
        if ranked:
            self.answer.focus = [f"office-loss-{number}" for number in range(1, len(ranked) + 1)]
        if marks["status"] != "complete":
            self.answer.missing("Для части ОПС-дней нет сопоставимой базы или цены потерь.")
        return self.answer


class Copilot:
    def __init__(self, web, knowledge=None):
        self.web = web
        self.knowledge = knowledge
        self.dataset = web.archive.manifest["dataset_id"]
        self.office_prefix = "V2-OPS-" if web.archive.manifest.get("dataset_schema_version") == 2 else "DEMO-OPS-"
        self._archive_diagnosis = lru_cache(maxsize=16)(self._load_diagnosis)

    def shared_office(self, plan):
        offices = {_mentioned_office(question.casefold(), self.office_prefix) for _, question in plan} - {None}
        return next(iter(offices)) if len(offices) == 1 else None

    def _load_diagnosis(self, office_id, resource, start, end):
        return self.web.daily_diagnosis({"office_id": office_id, "resource": resource, "start": start, "end": end})

    def answer(self, payload):
        if not isinstance(payload.get("question"), str):
            raise ValueError("Введите вопрос помощнику.")
        question = payload["question"].strip()
        if not 1 <= len(question) <= 400:
            raise ValueError("Введите вопрос длиной от 1 до 400 символов.")
        normalized = question.casefold()
        topic = payload.get("topic", "auto")
        if not isinstance(topic, str) or topic not in ("auto", *TOPICS):
            raise ValueError("Выберите тему из списка.")
        self.web._require("energy.read")
        previous_topic, previous = _read_context(payload.get("context"))
        if topic == "auto":
            topic = _topic(normalized)
            if topic is None and previous_topic and (
                _FOLLOW_UP.search(normalized) or _MONEY_QUESTION.search(normalized)
                or _text_parameters(previous_topic, normalized, self.office_prefix)
                or (previous_topic in {"anomaly", "works"} and _requested_days(normalized))
            ):
                topic = previous_topic
        reply = Answer(topic, question)
        if topic is None:
            reply.data["summary"] = "Выберите тему или уточните вопрос по данным приложения."
            reply.missing("Темы помощника: " + ", ".join(TOPICS.values()) + ".")
            return reply

        allowed = _CONTEXT_FIELDS[topic]
        inherited = previous if topic == previous_topic else {"office_id": previous.get("office_id")}
        inferred = _text_parameters(topic, normalized, self.office_prefix, original=question)
        supplied = payload.get("office_id")
        mentioned = inferred.get("office_id")
        if supplied and mentioned and supplied != mentioned:
            raise ValueError("В вопросе и в форме указаны разные отделения.")
        effective = {key: value for key, value in {**inherited, **inferred, **payload}.items()
                     if key in allowed and value is not None}
        if topic in {"anomaly", "works"} and "start" not in payload and _requested_days(normalized):
            effective.pop("start", None)
        office_id = effective.get("office_id") if "office_id" in allowed else supplied
        if office_id is not None and (not isinstance(office_id, str) or not 1 <= len(office_id) <= 100):
            raise ValueError("Выберите отделение из списка.")
        office = self.web.office_card(office_id)["office"] if office_id else None
        if office:
            self.web._require("energy.read", office)
        if topic in {"anomaly", "forecast", "works", "passport", "consumption", "modernization", "weather"} and not office:
            available = self.web.registry.list_offices(limit=2, **self.web._scope_filters("energy.read"))
            if len(available) == 1:
                office = available[0]
            else:
                reply.data["summary"] = "Укажите отделение, чтобы получить расчёт по его данным."
                reply.missing("Отделение для анализа.")
                return reply
        if topic in {"attention", "forecast", "modernization"} and office and office["id"] not in self.web.archive.offices:
            reply.data["summary"] = "Для выбранного отделения пока нет архивного ряда для этого сценария."
            reply.missing("История показаний или снимок оборудования за сопоставимый период.")
            reply.remember(office_id=office["id"])
            reply.fact("office", "Карточка отделения", office["name"], None,
                       _source("Реестр ОПС", _url("/registry", id=office["id"])), office_id=office["id"])
            return reply
        if topic == "loss_ranking":
            bounds = self._monthly_bounds({"resource": "all", **effective}, office, normalized, allow_all=True)
            query = {key: [value] for key, value in bounds.items() if value is not None}
            start, end = (date.fromisoformat(bounds[key]) for key in ("start", "end"))
            if not self.web.archive.start <= start < end <= self.web.archive.end:
                raise ValueError("Выберите период расчёта в пределах архива.")
            return LossRanking(reply, (self.web.financial_offices(query), bounds["resource"], start, end))
        handlers = {
            "attention": self._attention, "anomaly": self._anomaly, "portfolio": self._portfolio,
            "forecast": self._forecast, "staffing": self._staffing, "works": self._works,
            "passport": self._passport, "charges": self._charges, "consumption": self._consumption,
            "knowledge": self._knowledge, "incidents": self._incidents,
            "modernization": self._modernization, "weather": self._weather,
        }
        handlers[topic](reply, effective, normalized, office)
        if _MONEY_QUESTION.search(normalized):
            reply.prioritize_money()
        return reply

    def weather_reference(self, office_id, start, end):
        office = self.web.office_card(office_id)["office"]
        self.web._require("energy.read", office)
        archive = self.web.archive
        if office_id not in archive.offices:
            return []
        left, right = _date(start), _date(end)
        if not archive.start <= left < right <= archive.end or (right - left).days > 366:
            raise ValueError("Выберите период погоды до 366 дней в пределах архива.")
        rows = archive._weather({office_id}, start, end)
        return [{"date": day, "hdd18": hdd, "cdd22": cdd, "temperature_c": temperature}
                for (_, day), (hdd, cdd, temperature) in sorted(rows.items())]

    def _weather(self, reply, payload, question, office):
        params = self._monthly_bounds(payload, office, question)
        params.pop("resource")
        reply.remember(**params)
        rows = self.weather_reference(**params)
        reply.data["summary"] = "Наблюдения по климатической точке отделения из демоархива."
        if not rows:
            reply.missing("Погодный ряд для выбранного отделения.")
            return
        source = _source("Погодные данные", _url("/api/copilot/weather", **params), self.dataset,
                         start=params["start"], end_exclusive=params["end"])
        reply.fact("weather-days", "Дни с погодными данными", len(rows), "дней", source, office_id=office["id"])
        temperatures = [row["temperature_c"] for row in rows if row["temperature_c"] is not None]
        if temperatures:
            reply.fact("weather-temperature", "Средняя температура по доступным дням",
                       sum(temperatures) / len(temperatures), "°C", source, office_id=office["id"])
        for field in ("hdd18", "cdd22"):
            values = [row[field] for row in rows if row[field] is not None]
            if values:
                label = "Градусо-дни отопления" if field == "hdd18" else "Градусо-дни охлаждения"
                reply.fact("weather-" + field, label, sum(values), "градусо-дней", source, office_id=office["id"])

    def _knowledge(self, reply, payload, question, office):
        key = payload.get("document")
        if key is not None and not isinstance(key, str):
            raise ValueError("Раздел документации отсутствует.")
        matches = self.knowledge.search(question, document=key) if self.knowledge else []
        if not matches:
            reply.data["summary"] = "Уточните, какую методику или раздел PEI нужно найти."
            reply.missing("Подходящие разделы базы знаний.")
            return
        reply.data["summary"] = "В документации PEI найдены подходящие выдержки."
        for number, row in enumerate(matches, 1):
            href = f"/api/copilot/reference/{row['document']}/{row['section']}"
            reply.fact(f"reference-{number}", row["title"], row["excerpt"], None,
                       _source(row["title"], href, version=row["digest"][:12]))
        reply.focus = [fact["evidence_id"] for fact in reply.data["facts"]]

    def _incidents(self, reply, payload, question, office):
        scope = {"office_id": [office["id"]]} if office else {}
        rows = self.web.incidents.list(scope)["incidents"]
        active = [row for row in rows if row["work_status"] not in {"verified", "cancelled"}]
        urgent = [row for row in active if row["safety_priority"]]
        reply.remember(office_id=office["id"] if office else None)
        source = _source("Реестр инцидентов", _url("/incidents", **({"office_id": office["id"]} if office else {})))
        reply.data["summary"] = "Незавершённые инциденты с приоритетом безопасности в разрешённой области."
        reply.fact("urgent-incidents", "Инциденты с приоритетом безопасности", len(urgent), "инцидентов", source)
        reply.fact("open-incidents", "Все незавершённые инциденты", len(active), "инцидентов", source)
        for number, row in enumerate(urgent[:10], 1):
            incident_source = {**source, "href": _url("/incidents", id=row["id"], office_id=row["office_id"])}
            reply.fact(f"delay-{number}", "Заданная диспетчером ставка потерь",
                       row["loss_per_hour"], "₽/ч", incident_source, office_id=row["office_id"])
        if urgent:
            reply.missing("Для оценки конкретной отсрочки укажите её длительность и проверьте ставки по инцидентам.")
            reply.recommendation("Сравните порядок выездов в кризисном навигаторе.", "urgent-incidents",
                                 "Стоимость задержки в маршруте использует ставки диспетчера.")

    def _attention(self, reply, payload, question, office):
        region = payload.get("region_id")
        if region is not None and (not isinstance(region, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", region)):
            raise ValueError("Укажите код региона из реестра.")
        as_of = _date(payload["as_of"]).isoformat() if "as_of" in payload else None
        overview = self.web.infrastructure_overview({"as_of": [as_of]})
        reply.remember(as_of=overview["as_of"], office_id=office["id"] if office else None, region_id=region)
        available = (row for row in overview["offices"] if (not office or row["id"] == office["id"])
                     and (not region or row["region_id"] == region) and row["expected_failures"] is not None)
        rows = sorted(available, key=lambda row: (-row["expected_failures"], row["id"]))[:5]
        reply.data["summary"] = "Отделения с наибольшим ожидаемым числом первых отказов в доступной выборке."
        for row in rows:
            key = f"risk-{row['id']}"
            source = _source("Прогноз по ОПС", _url("/simulation/office", office_id=row["id"], as_of=overview["as_of"]),
                             self.dataset, as_of=overview["as_of"], horizon_days=overview["horizon_days"])
            reply.fact(key, "Ожидаемое число первых отказов", row["expected_failures"],
                       "отказов", source, office_id=row["id"])
            reply.fact(f"coverage-{row['id']}", "Покрытие расчётом по весу критичности",
                       row["coverage"] * 100, "%", source, office_id=row["id"])
        if rows:
            reply.recommendation("Откройте прогноз по отделению и проверьте оборудование с наибольшим риском.",
                                 f"risk-{rows[0]['id']}", "Прогноз использует синтетический архив.")
        else:
            reply.missing("Доступные отделения со снимком оборудования в выбранной области.")

    def _anomaly(self, reply, payload, question, office):
        resource = payload.get("resource", "electricity")
        if not isinstance(resource, str) or resource not in RESOURCES:
            raise ValueError("Выберите электричество, тепло, воду или газ.")
        archived = office["id"] in self.web.archive.offices
        default_end = self.web.archive.end if archived else datetime.now(ZoneInfo(office["timezone"])).date()
        end = _date(payload["end"]) if "end" in payload else default_end
        default_start = date.fromordinal(max(1, end.toordinal() - (_requested_days(question) or 30)))
        if archived:
            default_start = max(self.web.archive.start, default_start)
        start = _date(payload["start"]) if "start" in payload else default_start
        bounds = {"office_id": office["id"], "resource": resource, "start": start.isoformat(), "end": end.isoformat()}
        if archived:
            self.web._require_simulation_office(office["id"])
            result = self._archive_diagnosis(**bounds)
        else:
            result = self.web.daily_diagnosis(bounds)
        reply.remember(**bounds)
        analysis = result["analysis"]
        status = analysis["status"]
        explanation = {
            "available": "Диагностика рассчитана по сопоставимой истории за выбранный период.",
            "low_confidence": "Истории недостаточно для уверенной суточной диагностики.",
            "unavailable": "Для надёжной суточной диагностики не хватает наблюдений.",
            "not_applicable": "В данных отделения выбранный ресурс отсутствует.",
        }
        reply.data["summary"] = explanation[status]
        if status != "available":
            reply.missing("Проверенные суточные показания и сопоставимые факторы расхода.")
        link = _url("/anomalies", **bounds)
        source = _source("Суточная диагностика", link, self.dataset if archived else None, analysis.get("model_version"),
                         start=bounds["start"], end_exclusive=bounds["end"])
        if status == "available":
            reply.fact("episode-count", "Эпизоды превышения порога модели", len(analysis["episodes"]),
                       "эпизодов", source, office_id=office["id"])
        for number, card in enumerate(result["recommendations"][:5], 1):
            if card["status"] != "potential":
                reply.missing("Полные проверенные показания и история для оценки всех дней.")
                continue
            observation = card["observation"]
            episode_source = {**source, "period": card["period"]}
            key = f"episode-{number}"
            reply.fact(key, "Суммарное превышение над базой", observation["excess"],
                       card["unit"], episode_source, office_id=office["id"])
            if observation["residual_cost_rub"] is not None:
                reply.fact(f"cost-{number}", "Оценка по переменному тарифу", observation["residual_cost_rub"],
                           "₽", episode_source, office_id=office["id"])
            else:
                reply.missing("Переменный тариф на весь эпизод.")
            reply.data["hypotheses"].append({
                "text": card["hypothesis"], "support": [key],
                "contradictions": [], "limitations": ["Причину нужно проверить на месте."],
            })
            reply.recommendation(card["action"]["summary"], key, *card["action"]["checks"])
            reply.data["recommendations"][-1]["incident_signal"] = {
                **bounds, "source_mode": "daily", "recommendation_id": card["id"],
            }

    def _passport(self, reply, payload, question, office):
        office_id = office["id"]
        passport = self.web.office_passport(office_id)
        source = _source("Паспорт ОПС", _url("/registry", id=office_id), office["dataset_id"])
        reply.remember(office_id=office_id)
        reply.data["summary"] = "Сведения из действующей карточки отделения."
        for field, label in (("name", "Отделение"), ("address_label", "Адрес"), ("timezone", "Часовой пояс")):
            value = passport["office"][field]
            if value:
                reply.fact(field, label, value, None, source, office_id=office_id)
            else:
                reply.missing(label + ".")
        reply.fact("open-work-count", "Запланированные работы", passport["open_work_count"],
                   "работ", source, office_id=office_id)

    def _monthly_bounds(self, payload, office, question="", *, allow_all=False):
        resource = payload.get("resource", "electricity")
        if not isinstance(resource, str) or (resource not in RESOURCES and not (allow_all and resource == "all")):
            raise ValueError("Выберите электричество, тепло, воду или газ.")
        office_id = office["id"] if office else None
        archived = office is None or office["dataset_id"] is not None
        default_end = self.web.archive.end if archived else datetime.now(ZoneInfo(office["timezone"])).date()
        end = _date(payload["end"]) if "end" in payload else default_end.replace(day=1)
        if "start" not in payload and "end" not in payload:
            months = ("январ", "феврал", "март", "апрел", "мае", "июне", "июле", "август", "сентябр", "октябр", "ноябр", "декабр")
            for month, name in enumerate(months, 1):
                match = re.search(r"\b" + name + r"\w*\b(?:\s+(20[0-9]{2}))?", question)
                if match:
                    last = end - timedelta(days=1)
                    year = int(match[1]) if match[1] else last.year - (month > last.month)
                    end = date(year + (month == 12), month % 12 + 1, 1)
                    break
        if end.year == 1 and end.month == 1:
            raise ValueError("Укажите более позднюю дату окончания.")
        previous_month = (end.replace(day=1) - timedelta(days=1)).replace(day=1)
        start = _date(payload["start"]) if "start" in payload else previous_month
        if start.day != 1 or end.day != 1 or not 1 <= (end - start).days <= 366:
            raise ValueError("Выберите полные месяцы. Дата окончания — первое число после периода.")
        return {"office_id": office_id, "resource": resource, "start": start.isoformat(), "end": end.isoformat()}

    def _charges(self, reply, payload, question, office):
        bounds = self._monthly_bounds(payload, office, question)
        office_id, resource = bounds["office_id"], bounds["resource"]
        archived = office is None or office["dataset_id"] is not None
        query = {key: [value] for key, value in bounds.items() if value is not None}
        first = date.fromisoformat(bounds["start"])
        prior = (first - timedelta(days=1)).replace(day=1)
        query.update(reference_start=[prior.isoformat()], reference_end=[bounds["start"]])
        totals = self.web.home_summary(query)
        key = "current" if archived else "working_current"
        previous_key = "reference" if archived else "working_reference"
        reply.remember(**bounds)
        reply.data["summary"] = ("Переменные начисления по доступным данным демоархива." if archived
                                 else "Переменная часть по подтверждённым показаниям и тарифам.")
        for prefix, section, label, left, right in (
            ("current", key, "Начисления за выбранный период", bounds["start"], bounds["end"]),
            ("previous", previous_key, "Начисления за предыдущий месяц", prior.isoformat(), bounds["start"]),
        ):
            rollup = totals.get(section)
            row = rollup["by_resource"].get(resource) if rollup else None
            if row and row["known_rub"] is not None:
                scope = {"office_id": office_id} if office_id else {}
                href = _url("/financial", view="charges", resource=resource, start=left, end=right, **scope)
                source = _source("Начисления за ресурсы", href, self.dataset if archived else None,
                                 start=left, end_exclusive=right)
                suffix = " (известная часть)" if row["amount_rub"] is None else ""
                reply.fact(prefix + "-charges-rub", label + suffix, row["known_rub"], "₽", source, office_id=office_id)
                reply.fact(prefix + "-charges-coverage", "Покрытие начислениями",
                           f'{row["covered"]} / {row["eligible"]}', None, source, office_id=office_id)
            else:
                reply.missing(label + ".")
        if "почему" in question:
            if archived:
                office_ids = {row["id"] for row in self.web.financial_offices(query)}
                drivers = charge_drivers(self.web.archive, office_ids, resource, first,
                                         date.fromisoformat(bounds["end"]), prior)
                if drivers and drivers["paired"]:
                    href = _url("/financial", view="charges", **{key: value for key, value in bounds.items() if value is not None})
                    source = _source("Декомпозиция архивных начислений", href, self.dataset,
                                     start=bounds["start"], end_exclusive=bounds["end"],
                                     reference_start=prior.isoformat(), reference_end=bounds["start"])
                    reply.fact("volume-effect", "Вклад изменения объёма при прежней цене", drivers["volume_rub"], "₽", source)
                    reply.fact("price-effect", "Оставшийся вклад цены за единицу и округлений", drivers["price_rub"], "₽", source)
                    reply.fact("driver-coverage", "ОПС с сопоставимыми объёмом и основой НДС", drivers["paired"], "отделений", source)
                    reply.fact("driver-eligible", "ОПС с применимым ресурсом", drivers["eligible"], "отделений", source)
            reply.missing("Декомпозиция начислений показывает вклад объёма и цены. Для объяснения изменения самого объёма нужны данные об условиях эксплуатации.")

    def _consumption(self, reply, payload, question, office):
        bounds = self._monthly_bounds(payload, office)
        start, end = map(date.fromisoformat, (bounds["start"], bounds["end"]))
        if start.year < 2:
            raise ValueError("Для сравнения с прошлым годом выберите более поздний период.")
        prior_start, prior_end = start.replace(year=start.year - 1), end.replace(year=end.year - 1)
        reference = {"reference_start": prior_start.isoformat(), "reference_end": prior_end.isoformat()}
        office_id, resource = office["id"], bounds["resource"]
        reply.remember(**bounds)
        if office["dataset_id"] is not None:
            params = {"mode": "monthly", **bounds, **reference}
            report = self.web.demo({**params, "include_archive_estimate": True,
                                    "normalize_daily": (end - start).days != (prior_end - prior_start).days})
            estimate = report.get("archive_estimate")
            current = (estimate or report).get("current") or {}
            previous = (estimate or report).get("reference") or {}
            unit = self.web.archive.resources[resource]
            reply.data["summary"] = ("Модельное потребление из архива за выбранные месяцы." if estimate
                                     else "Сравнение архивных показаний за выбранные месяцы.")
            href = _url("/resources", **params)
        else:
            current, previous = (self._consumption_snapshot(office, resource, left, right) for left, right in
                                 ((start, end), (prior_start, prior_end)))
            unit = current.get("unit") or previous.get("unit")
            href = _url("/office-energy", office_id=office_id)
            reply.data["summary"] = "Сравнение подтверждённых показаний рабочего ОПС за выбранные месяцы."
        quantities = []
        for key, label, row, left, right in (
            ("current", "Расход за выбранный период", current, start, end),
            ("reference", "Расход за тот же период год назад", previous, prior_start, prior_end),
        ):
            quantity = row.get("quantity")
            quantities.append(Decimal(quantity) if quantity is not None else None)
            if quantity is None:
                reply.missing(label + ".")
            else:
                source = _source("Месячный учёт ресурсов", href, office["dataset_id"],
                                 start=left.isoformat(), end_exclusive=right.isoformat())
                reply.fact(key, label, quantity, row.get("unit") or unit, source, office_id=office_id)
        if current.get("unit") and previous.get("unit") and current["unit"] != previous["unit"]:
            reply.missing("Сопоставимая единица ресурса для обоих периодов.")
            return
        now, before = quantities
        if now is not None and before is not None:
            per_day = (end - start).days != (prior_end - prior_start).days
            difference = now / (end - start).days - before / (prior_end - prior_start).days if per_day else now - before
            source = _source("Сравнение двух периодов", href, office["dataset_id"],
                             start=start.isoformat(), end_exclusive=end.isoformat(), **reference)
            reply.fact("change", "Изменение среднего расхода в день" if per_day else "Изменение расхода",
                       difference, f"{unit}/day" if per_day else unit, source, office_id=office_id)

    def _consumption_snapshot(self, office, resource, start, end):
        if office["status"] == "archived" or not any(
            row.include_in_total and row.meter.resource == resource for row in self.web.ledger.meters(office["id"])
        ):
            return {}
        left, right = (period_date(day.isoformat(), office) for day in (start, end))
        report = charge_snapshot(self.web.ledger, office_id=office["id"], region_id=office["region_id"],
                                 start=left, end=right, timezone_name=office["timezone"])
        rows = [row for row in report["resources"] if row["resource"] == resource]
        return rows[0] if len(rows) == 1 and not rows[0]["estimated"] else {}

    def _portfolio(self, reply, payload, question, office):
        budget = payload.get("budget_rub")
        if budget is None:
            reply.data["summary"] = "Укажите бюджет для подбора мероприятий."
            reply.missing("Бюджет в рублях, например «50 000 ₽».")
            return
        candidates = [row for row in self.web.savings_portfolio_options()["candidates"]
                      if office is None or row["office_id"] == office["id"]]
        if not candidates:
            reply.data["summary"] = "В каталоге нет мероприятий для выбранной области доступа."
            reply.missing("Мероприятия с оценкой капитальных затрат и годовой экономии.")
            return
        args = {"mode": "optimize", "budget_rub": budget, "horizon_months": payload.get("horizon_months", 12),
                "candidate_ids": [row["id"] for row in candidates], "required_ids": []}
        result = self.web.savings_portfolio(args)
        params = {"budget_rub": result["budget_rub"], "horizon_months": result["horizon_months"]}
        if office:
            params["office_id"] = office["id"]
        reply.remember(**{**params, "budget_rub": str(result["budget_rub"])})
        source = _source("Портфель экономии", _url("/savings-portfolio", **params), self.dataset,
                         result["model_version"], horizon_months=result["horizon_months"])
        reply.data["summary"] = "Подбор в пределах бюджета по чистому эффекту за расчётный горизонт."
        for key, label in (("budget_rub", "Бюджет"), ("capex_rub", "Вложения в выбранные меры"),
                           ("horizon_net_effect_rub", "Чистый эффект за горизонт")):
            reply.fact(key, label, result[key], "₽", source)
        for row in result["selected"]:
            reply.fact(f"measure-{row['id']}", row["title"], row["annual_net_savings_rub"],
                       "₽/год", source, office_id=row["office_id"])
        if result["selected"]:
            reply.recommendation("Сверьте вложения и годовой эффект с фактическими тарифами и сметой.",
                                 "horizon_net_effect_rub", "Каталог содержит демонстрационные оценки.")
        else:
            reply.missing("Меры с положительным эффектом на выбранном горизонте в пределах бюджета.")

    def _modernization(self, reply, payload, question, office):
        as_of = _date(payload["as_of"]).isoformat() if "as_of" in payload else self.web.office_simulation.date_max
        selection = {key: payload[key] for key in ("asset_id", "replacement_date") if key in payload}
        parameters = {"office_id": office["id"], "as_of": as_of, **selection}
        reply.remember(**parameters)
        if selection.keys() != {"asset_id", "replacement_date"}:
            reply.data["summary"] = "Укажите позицию оборудования и дату замены для расчёта сценария."
            if "asset_id" not in selection:
                reply.missing("Код позиции из каталога оборудования выбранного ОПС.")
            if "replacement_date" not in selection:
                reply.missing("Дата замены в формате ГГГГ-ММ-ДД.")
            source = _source("Каталог оборудования для прогноза", _url("/simulation/office", **parameters), self.dataset)
            reply.fact("modernization-catalog", "Открыть доступные позиции", None, None, source, office_id=office["id"])
            return
        result = self.web.simulate_office(parameters)
        source = _source("Сценарий замены оборудования", _url("/simulation/office", **parameters),
                         self.dataset, result["versions"].get("analytical"), **result["period"])
        reply.data["summary"] = "Оценка сценария замены для выбранной позиции оборудования."
        for metric, label, unit in (("capex", "Капитальные затраты по архивной оценке", "₽"),
                                    ("resource_cost", "Изменение расходов на ресурсы", "₽")):
            item = result["comparison"].get(metric) or {}
            if item.get("delta") is not None:
                reply.fact("modernization-" + metric, label, item["delta"], unit, source, office_id=office["id"])
        if not any(fact["evidence_id"] == "modernization-resource_cost" for fact in reply.data["facts"]):
            reply.missing("Для оценки изменения потребления нужны энергетическая модель и данные о мощности и режимах до и после замены.")

    def _forecast(self, reply, payload, question, office):
        as_of = _date(payload["as_of"]).isoformat() if "as_of" in payload else self.web.office_simulation.date_max
        result = self.web.simulate_office({"office_id": office["id"], "as_of": as_of})
        reply.remember(office_id=office["id"], as_of=as_of)
        value = result["baseline"]["analytical"]["expected_failures"]
        source = _source("Прогноз по ОПС", _url("/simulation/office", office_id=office["id"], as_of=as_of),
                         self.dataset, result["versions"].get("analytical"), as_of=as_of, **result["period"])
        reply.data["summary"] = "Прогноз первых отказов оборудования на год по выбранному снимку."
        reply.fact("failures", "Ожидаемое число первых отказов", value, "отказов", source, office_id=office["id"])
        reply.fact("assets", "Позиции оборудования в прогнозе", len(result["asset_catalog"]),
                   "позиций", source, office_id=office["id"])
        reply.recommendation("Откройте прогноз, чтобы сравнить базу со сценарием замены конкретной позиции.",
                             "failures", "Модель использует возраст и нормативный срок службы оборудования.")

    def _staffing(self, reply, payload, question, office):
        arrival = payload.get("arrival_rate")
        crews = payload.get("crews", 4)
        from_register = arrival is None and bool(re.search(r"текущ|фактич", question))
        if from_register:
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=28)
            rows = self.web.incidents.list({"office_id": [office["id"]]} if office else {})["incidents"]
            count = sum(start <= row["created_at"] < end for row in rows)
            source = _source("Реестр инцидентов", _url("/incidents", **({"office_id": office["id"]} if office else {})),
                             start=start.date().isoformat(), end_exclusive=end.date().isoformat())
            reply.fact("incoming-incidents", "Зарегистрированные инциденты за последние четыре недели",
                       count, "заявок", source, office_id=office["id"] if office else None)
            if not count:
                reply.data["summary"] = "За контрольное окно в разрешённой области не зарегистрированы новые инциденты."
                reply.remember(crews=crews)
                reply.missing("Задайте ожидаемый поток заявок, чтобы оценить численность по модели очереди.")
                return
            arrival = count / 20
        result = compare_crews({"crews": crews, "arrival_rate": arrival})
        analysis = result["variant"]["analytical"]
        best = analysis["best_crews"]
        params = {"crews": crews}
        if arrival is not None:
            params["arrival_rate"] = arrival
        source = _source("Лаборатория сценариев", _url("/simulation", **params) + "#staffing",
                         result["snapshot_id"], result["versions"]["analytical"], **result["period"])
        reply.data["summary"] = ("Модель ремонтной очереди по зарегистрированным инцидентам. "
                                 "Принято пять рабочих дней в неделю." if from_register else
                                 "Оценка численности по демонстрационной модели ремонтной очереди.")
        actual_arrival = result["comparison"]["arrival_rate"]["variant"]["value"]
        reply.remember(crews=crews, arrival_rate=actual_arrival)
        reply.fact("arrival-rate", "Входящий поток в модели", actual_arrival, "заявок/раб. день", source)
        if best is not None:
            option = next(row for row in analysis["options"] if row["crews"] == best)
            reply.fact("best-crews", "Число бригад с минимальными полными затратами", best, "бригад", source)
            reply.fact("daily-cost", "Полные затраты при этом числе бригад",
                       option["total_cost"], "₽/раб. день", source)
            reply.recommendation("Сверьте поток заявок, скорость обслуживания и простой с рабочими данными.",
                                 "best-crews", "В модели используются демонстрационные ставки и скорость обслуживания.")
        else:
            reply.missing("В диапазоне 3–11 бригад нет устойчивого варианта для такого потока.")
        reply.missing("Производительность бригад и стоимость простоя на рабочих данных.")

    def _works(self, reply, payload, question, office):
        today = datetime.now(ZoneInfo(office["timezone"])).date()
        end = _date(payload["end"]) if "end" in payload else today + timedelta(days=1)
        start = _date(payload["start"]) if "start" in payload else end - timedelta(days=_requested_days(question) or 90)
        params = {"office_id": office["id"], "start": start.isoformat(), "end": end.isoformat()}
        results = self.web.work_list({key: [value] for key, value in params.items()})
        reply.remember(**params)
        source = _source("Календарь работ", _url("/operations", **params),
                         start=params["start"], end_exclusive=params["end"])
        rows = results["works"]
        reply.data["summary"] = "Работы по выбранному отделению за указанный период."
        reply.fact("works-total", "Работы в календаре", len(rows), "работ", source, office_id=office["id"])
        for number, work in enumerate(rows[:5], 1):
            work_source = {**source, "href": _url("/operations", **params, work_id=work["id"], planned_day=work["planned_day"])}
            reply.fact(f"work-{number}", "Запись календаря", work["title"], None, work_source, office_id=office["id"])
        reply.missing("Сопоставимые показания после работ для вывода о повторении расхода.")
