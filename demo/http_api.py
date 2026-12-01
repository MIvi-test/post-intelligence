"""ASGI entry point for the PEI application and its existing HTTP contract."""

from decimal import Decimal, DecimalException
from functools import lru_cache, partial
from io import BytesIO
from time import monotonic
from uuid import uuid4
from urllib.parse import parse_qs, urlencode, urlsplit
import argparse
from contextlib import asynccontextmanager
import asyncio
import csv
import json
import logging
import os
from ipaddress import ip_address
from pathlib import Path

import anyio
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
import segno
import uvicorn

from backend.analytics.archive import DemoArchive
from backend.analytics.postgres_archive import PostgresArchiveSource
from backend.database import Database, DatabaseError, IntegrityError
from demo.access import AccountConflict, InvalidCredentials
from demo.copilot import Copilot, LossRanking, TOPICS, may_use_model_planner, merge_evidence, related_questions, research_plan
from demo.copilot_history import CopilotHistory
from demo.copilot_knowledge import CopilotKnowledge
from demo.copilot_model import CopilotModel
from demo.energy_web import MAX_BODY, PUBLIC_PATHS, REQUEST_ACTOR, SESSION_COOKIE, STATIC_FILES, STATIC_ROOT, WebDemo
from demo.energy_workflow import _encode
from demo.financial_screen import build_financial_screen, calculate_archive_costs
from demo.geography import ADDITIONAL_PATH, PILOT_PATH
from demo.map_layers import ArchiveResourceLayer, infrastructure_layers
from demo.metrics import Metrics
from demo.office_registry import OfficeConflict
from demo.operations import WorkConflict
from demo.receipt_comparison import ReceiptConflict
from demo.road_routing import RoadRoutingUnavailable
from demo.simulation_office import ReplayUnavailable


_FRONTEND_PAGES = {
    "/": "home.html",
    "/resources": "resources.html",
    "/anomalies": "anomalies.html",
    "/automation": "automation.html",
    "/copilot": "copilot.html",
    "/financial": "financial.html",
    "/geography/import": "geography-import.html",
    "/incidents": "incidents.html",
    "/infrastructure-map": "index.html",
    "/login": "login.html",
    "/navigation": "navigation.html",
    "/office-energy": "office-energy.html",
    "/operations": "operations.html",
    "/passport": "passport.html",
    "/registry": "registry.html",
    "/registry/settings": "registry-settings.html",
    "/savings-portfolio": "savings-portfolio.html",
    "/simulation": "simulation.html",
    "/simulation/closure": "simulation-scenarios.html",
    "/simulation/crisis": "simulation-scenarios.html",
    "/simulation/history": "simulation-history.html",
    "/simulation/modernization": "simulation-scenarios.html",
    "/simulation/monte-carlo": "simulation-scenarios.html",
    "/simulation/office": "office-forecast.html",
}
_NOT_READY = {"error": "Хранилище PostgreSQL недоступно."}
_POLICIES = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
}


def _json(body, status=200, *, headers=None):
    return Response(json.dumps(body, ensure_ascii=False, default=_encode, allow_nan=False),
                    status, headers, "application/json")


def _reject(status, message):
    return _json({"error": message}, status)


def _query(request):
    return parse_qs(request.url.query, keep_blank_values=True)


def _param(request, name):
    return _query(request)[name][0]


def _cookie(token, age, public_origin):
    secure = "; Secure" if public_origin and public_origin.startswith("https://") else ""
    return f"{SESSION_COOKIE}={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}"


def _loopback_request(request, public_origin):
    host, origin = request.headers.get("host"), request.headers.get("origin")
    if public_origin:
        return host == urlsplit(public_origin).netloc and origin in (None, public_origin)
    port = request.scope["server"][1]
    hosts = {"localhost", "127.0.0.1"} if port == 80 else set()
    hosts.update((f"localhost:{port}", f"127.0.0.1:{port}"))
    return host in hosts and origin in (None, f"http://{host}")


def _binary(body, media, attachment=None):
    headers = {"Content-Disposition": f'attachment; filename="{attachment}"'} if attachment else None
    return Response(body, headers=headers, media_type=media)


def create_app(web, public_origin=None, *, metrics=None):
    @asynccontextmanager
    async def lifespan(_):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(warm_model)
            tasks.start_soon(index_knowledge)
            yield
            tasks.cancel_scope.cancel()

    async def index_knowledge():
        await anyio.to_thread.run_sync(knowledge.index_vectors, abandon_on_cancel=True)

    async def warm_model():
        try:
            model = await anyio.to_thread.run_sync(configured_model, abandon_on_cancel=True)
            if model.url and model.provider == "ollama":
                status = await anyio.to_thread.run_sync(model.warmup, abandon_on_cancel=True)
                log.info("copilot_warmup result=%s", status or "ready")
        except (DatabaseError, ValueError):
            log.warning("copilot_warmup result=configuration_unavailable")

    api = FastAPI(title="Post Energy Intelligence", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    # The domain uses one connection per store and mutable preview state.
    # Serialize domain calls on this instance, including each multi-store operation.
    guard = anyio.Lock()
    map_layer_limiter = anyio.CapacityLimiter(1)
    financial_limiter = anyio.CapacityLimiter(1)
    financial_costs = lru_cache(maxsize=8)(partial(calculate_archive_costs, web.archive))
    financial_report = partial(build_financial_screen, web.archive, load_costs=financial_costs)
    knowledge = CopilotKnowledge(web)
    copilot = Copilot(web, knowledge)
    history = CopilotHistory(web)
    try:
        default_model = CopilotModel()
    except ValueError:
        logging.getLogger(__name__).warning("Invalid default Copilot provider configuration")
        default_model = CopilotModel("", "", "ollama")
    with web.database.connect() as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS copilot_model_settings (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            endpoint TEXT NOT NULL, model TEXT NOT NULL
        )""")

        connection.execute("""ALTER TABLE copilot_model_settings
            ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'ollama'""")

    def configured_model():
        with web.database.connect() as connection:
            row = connection.execute("SELECT endpoint, model, provider FROM copilot_model_settings WHERE singleton").fetchone()
        return CopilotModel(row["endpoint"], row["model"], row["provider"]) if row else default_model

    def model_settings(_):
        web._require("access.manage")
        return configured_model()

    def model_details(model):
        return {"endpoint": model.endpoint, "model": model.model, "provider": model.provider}

    async def list_model_settings(_, __, model):
        try:
            models = await anyio.to_thread.run_sync(model.models)
            error = ""
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            models = []
            error = "Не удалось получить список моделей. Проверьте адрес, доступность и настройки авторизации."
        return _json({**model_details(model), "models": models, "error": error})

    def model_from_payload(_, payload):
        web._require("access.manage")
        endpoint = payload["endpoint"]
        model_name = payload["model"]
        if not isinstance(endpoint, str) or not isinstance(model_name, str):
            raise ValueError("Укажите адрес и название модели.")
        endpoint, model_name = endpoint.strip(), model_name.strip()
        if not endpoint or not model_name or len(endpoint) > 500 or len(model_name) > 200:
            raise ValueError("Укажите адрес и название модели.")
        return CopilotModel(endpoint, model_name, payload.get("provider", "ollama"))

    async def check_model_settings(_, __, model):
        failure = await anyio.to_thread.run_sync(model.check)
        if failure:
            messages = {
                "unauthorized": "Провайдер отклонил авторизацию. Проверьте ключ и URL на сервере приложения.",
                "not_found": "Модель или маршрут API отсутствует. Проверьте имя модели и базовый URL.",
                "timeout": "Сервис моделей не ответил вовремя.",
                "invalid_response": "Ответ провайдера не соответствует формату API.",
                "rate_limit": "Провайдер ограничил частоту запросов.",
            }
            return _reject(502, messages.get(failure, "Не удалось проверить модель. Проверьте адрес и доступность API."))
        return _json(model_details(model))

    def save_model_settings(request, payload):
        model = model_from_payload(request, payload)
        with web.database.connect() as connection:
            connection.execute("""INSERT INTO copilot_model_settings (singleton, endpoint, model, provider)
                VALUES (TRUE, %s, %s, %s) ON CONFLICT (singleton) DO UPDATE
                SET endpoint = EXCLUDED.endpoint, model = EXCLUDED.model, provider = EXCLUDED.provider""",
                (model.endpoint, model.model, model.provider))
        return model_details(model)

    log = logging.getLogger("uvicorn.error")
    policies = dict(_POLICIES)
    image_sources = "'self' blob: data:"
    if web.road_routing.tile_origin:
        image_sources += f" {web.road_routing.tile_origin}"
    policies["Content-Security-Policy"] += f"; img-src {image_sources}; worker-src 'self'"
    frontend = STATIC_ROOT.parents[1] / "frontend" / "dist"
    assets = frontend / "assets"
    if assets.is_dir():
        api.mount("/frontend-assets/assets", StaticFiles(directory=assets), name="frontend-assets")
    map_data = STATIC_ROOT / "map-data"
    if map_data.is_dir():
        api.mount("/map-data", StaticFiles(directory=map_data), name="map-data")

    @api.middleware("http")
    async def apply_policies(request, call_next):
        started = monotonic()
        status = 500
        try:
            health_probe = (request.url.path == "/healthz" and request.client and request.client.host == "127.0.0.1")
            if health_probe or _loopback_request(request, public_origin):
                response = await call_next(request)
            else:
                response = _reject(403, "Используйте настроенный адрес сервера.")
            for key, value in policies.items():
                response.headers[key] = value
            if request.url.path.startswith("/map-data/") and response.status_code in (200, 206, 304):
                response.headers["Cache-Control"] = "public, max-age=3600"
                if request.url.path.endswith((".pmtiles", ".pbf")):
                    response.headers["Content-Type"] = "application/octet-stream"
            status = response.status_code
            return response
        finally:
            if metrics is not None:
                metrics.observe(request, status, monotonic() - started)

    def dispatch(request, handler, body, public, *, raw=False):
        auth = web.auth
        token = request.cookies.get(SESSION_COOKIE)
        try:
            actor = auth.lookup(token) if auth else None
        except DatabaseError:
            return _json(_NOT_READY, 503)
        path = request.url.path
        if path == "/login" and (auth is None or actor is not None):
            passport = _query(request).get("passport", [""])[0]
            location = "/passport?" + urlencode({"office_id": passport}) if passport else "/"
            return Response(status_code=303, headers={"Location": location})
        if auth and actor is None and not public:
            if path in STATIC_FILES and STATIC_FILES[path][0].endswith(".html"):
                location = "/login"
                office = _query(request).get("office_id")
                if path == "/passport" and office:
                    location += "?" + urlencode({"passport": office[0]})
                return Response(status_code=303, headers={"Location": location})
            return _reject(401, "Войдите в учётную запись.")
        context = REQUEST_ACTOR.set(actor)
        try:
            if body is not None:
                if not body:
                    return _reject(413, "Пустой или слишком большой запрос.")
                media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
                if media_type != "application/json":
                    raise ValueError("Ожидается запрос JSON.")
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError("Ожидается объект с параметрами сценария.")
                result = handler(request, payload)
            else:
                result = handler(request)
            return result if raw or isinstance(result, Response) else _json(result)
        except InvalidCredentials:
            return _reject(401, "Неверное имя пользователя или пароль.")
        except PermissionError as error:
            return _reject(403, str(error))
        except KeyError as error:
            return _reject(400, f"Нет обязательного поля: {error.args[0]}.")
        except (OfficeConflict, WorkConflict, AccountConflict, ReplayUnavailable, ReceiptConflict) as error:
            return _reject(409, str(error))
        except LookupError as error:
            return _reject(410 if path == "/api/confirm" or path.startswith("/api/sample/") else 404, str(error))
        except (TypeError, ValueError, OSError, csv.Error, DecimalException, OverflowError, IntegrityError) as error:
            return _reject(400, str(error))
        except RoadRoutingUnavailable as error:
            return _reject(502 if web.road_routing.routing_enabled else 503, str(error))
        except DatabaseError:
            return _json(_NOT_READY, 503)
        finally:
            REQUEST_ACTOR.reset(context)

    def add(path, method, handler, *, public=False, max_body=MAX_BODY, after=None):
        async def endpoint(request: Request):
            body = None
            if method == "POST":
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > max_body:
                        return _reject(413, "Пустой или слишком большой запрос.")
                    body.extend(chunk)
            async with guard:
                call = lambda: dispatch(request, handler, body, public, raw=after is not None)
                result = await anyio.to_thread.run_sync(call)
            if after is not None and not isinstance(result, Response):
                return await after(request, body, result)
            return result

        api.add_api_route(path, endpoint, methods=[method], name=method.lower() + path)

    async def health(request: Request):
        async with guard:
            try:
                await anyio.to_thread.run_sync(web.check_ready)
            except DatabaseError:
                return _json({"status": "unavailable"}, 503)
            return _json({"status": "ok"})

    api.add_api_route("/healthz", health, methods=["GET"])

    def copilot_turn(_, payload):
        mode = payload.get("mode", "ai")
        if mode not in ("system", "ai"):
            raise ValueError("Выберите системный режим или ответ с ИИ.")
        plan = research_plan(payload)
        keywords = knowledge.approved_keywords(payload["question"]) if may_use_model_planner(payload) else []
        return plan, history.identity(), configured_model() if mode == "ai" else None, keywords

    async def finish_copilot(request, body, turn, emit=None):
        started = monotonic()
        plan, identity, language_model, keywords = turn
        if language_model and language_model.url and keywords:
            if emit:
                await emit("status", {"stage": "planning", "message": "Выбираем инструменты PEI"})
            selected = await anyio.to_thread.run_sync(language_model.plan, keywords, abandon_on_cancel=True)
            if selected:
                plan = [(topic, plan[0][1]) for topic in selected]
        answers = []
        shared_office = copilot.shared_office(plan)
        partial_errors = []
        if emit:
            await emit("status", {"stage": "research", "message": "Собираем данные PEI"})

        results = [None] * len(plan)

        async def run_tool(index, topic, question):
            tool_start = monotonic()
            label = TOPICS.get(topic) or "Подбор расчёта PEI"
            if emit:
                await emit("tool_started", {"id": index, "label": label})

            def perform(_, payload):
                if history.identity() != identity:
                    raise PermissionError("Область доступа изменилась. Задайте вопрос заново.")
                if topic:
                    payload = {**payload, "topic": topic, "question": question}
                    if shared_office and not payload.get("office_id"):
                        payload["office_id"] = shared_office
                return copilot.answer(payload)

            async with guard:
                result = await anyio.to_thread.run_sync(
                    lambda: dispatch(request, perform, body, False, raw=True),
                )
            if isinstance(result, LossRanking):
                try:
                    result = await anyio.to_thread.run_sync(
                        result.calculate, web.archive, financial_costs, limiter=financial_limiter,
                    )
                except (ValueError, OSError, DatabaseError):
                    result = _reject(422, "Не удалось рассчитать рейтинг. Проверьте период и доступность архива.")
                async with guard:
                    scope = await anyio.to_thread.run_sync(
                        lambda: dispatch(request, lambda _: history.identity(), None, False, raw=True),
                    )
                if scope != identity:
                    result = _reject(403, "Область доступа изменилась. Задайте вопрос заново.")
            seconds = monotonic() - tool_start
            if metrics:
                metrics.copilot_tool.labels(topic or "auto").observe(seconds)
            log.info("copilot_tool topic=%s seconds=%.3f status=%s", topic or "auto", seconds,
                     result.status_code if isinstance(result, Response) else "ok")
            if emit:
                outcome = ({"status": "unavailable"} if isinstance(result, Response)
                           else {"status": "ok", "facts": len(result.data["facts"])})
                await emit("tool_completed", {"id": index, **outcome})
            results[index - 1] = (result, label)

        sequential = "затем" in json.loads(body)["question"].casefold()
        if sequential:
            for index, (topic, question) in enumerate(plan, 1):
                if index > 1 and monotonic() - started > 60:
                    partial_errors.append("Оставшиеся расчёты пропущены из-за лимита времени исследования.")
                    break
                await run_tool(index, topic, question)
                item = results[index - 1]
                if isinstance(item[0], Response) and item[0].status_code in {401, 403}:
                    return item[0]
        else:
            async with anyio.create_task_group() as tasks:
                for index, (topic, question) in enumerate(plan, 1):
                    tasks.start_soon(run_tool, index, topic, question)

        for item in results:
            if item is None:
                continue
            result, label = item
            if isinstance(result, Response):
                if result.status_code in {401, 403} or len(plan) == 1:
                    return result
                partial_errors.append(f"Не удалось получить данные: {label}.")
            else:
                answers.append(result)

        if not answers:
            return _reject(422, "Не удалось выполнить расчёты. Уточните отделение, ресурс или период.")
        answer = merge_evidence(answers[0], answers[1:])
        for message in partial_errors:
            answer.missing(message)
        facts = answer.data["facts"]
        answer.data["research_topics"] = [reply.data["topic"] for reply in answers if reply.data["topic"]]
        answer.data["related_questions"] = related_questions(answer)
        comparison = [fact["evidence_id"] for fact in facts
                      if fact["evidence_id"].endswith(("-charges-rub", "current", "reference"))
                      and isinstance(fact["value"], (int, float, Decimal)) and fact["value"] >= 0]
        if len(comparison) == 2:
            answer.data["chart"] = comparison
        if emit:
            await emit("sources", [fact["source"] for fact in facts])
            if "chart" in answer.data:
                await emit("chart", {"evidence_ids": comparison})
        failure = None
        highlights = None
        streamed = []
        streamed_ids = []

        def save_answer(_, payload):
            entry = history.save(payload, answer.data, expected_identity=identity)
            return {**answer.data, "history_id": entry["id"]}

        async def persist():
            async with guard:
                return await anyio.to_thread.run_sync(
                    lambda: dispatch(request, save_answer, body, False, raw=emit is not None),
                )

        def mark_partial(reason):
            answer.data.update(partial=True, fallback_reason=reason)

        if language_model:
            if emit:
                await emit("status", {"stage": "synthesis", "message": "Формируем ответ по найденным данным"})

            async def block(paragraph, evidence_ids):
                if metrics and not streamed:
                    metrics.copilot_first_block.observe(monotonic() - started)
                separator = "\n\n" if streamed else ""
                streamed.append(paragraph)
                streamed_ids.extend(evidence_ids)
                await emit("delta", {"text": separator + paragraph})

            def provider_delta(paragraph, evidence_ids):
                anyio.from_thread.check_cancelled()
                anyio.from_thread.run(block, paragraph, evidence_ids)

            try:
                generated, failure = await anyio.to_thread.run_sync(
                    partial(language_model.summarize, answer, on_delta=provider_delta if emit else None),
                    abandon_on_cancel=True,
                )
            except anyio.get_cancelled_exc_class():
                if streamed:
                    answer.data.update(summary="\n\n".join(streamed), mode=language_model.provider,
                                       language_model=language_model.model, requested_mode="ai",
                                       highlights=list(dict.fromkeys(streamed_ids)))
                    mark_partial("interrupted")
                    with anyio.move_on_after(3, shield=True):
                        await persist()
                raise
            if generated:
                answer.data["summary"], highlights = generated
                answer.data.update(mode=language_model.provider, language_model=language_model.model)
                if failure:
                    mark_partial(failure)
        answer.data["requested_mode"] = "ai" if language_model else "system"
        if failure:
            answer.data["fallback_reason"] = failure
        if highlights is None:
            highlights = answer.focus if answer.focus is not None else [fact["evidence_id"] for fact in facts[:3]]
        answer.data["highlights"] = highlights
        log.info("copilot_answer topic=%s mode=%s fallback=%s evidence_count=%d seconds=%.3f",
                 answer.data["topic"] or "unknown", answer.data["mode"], failure or "-", len(facts), monotonic() - started)
        if emit and not streamed:
            if metrics:
                metrics.copilot_first_block.observe(monotonic() - started)
            await emit("delta", {"text": answer.data["summary"]})
        result = await persist()
        if metrics:
            metrics.copilot_duration.observe(monotonic() - started)
            metrics.copilot_outcome.labels(answer.data["mode"], failure or "none").inc()
        return result

    async def stream_copilot(request, body, turn):
        async def events():
            send, receive = anyio.create_memory_object_stream(16)

            async def emit(event, data):
                await send.send(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=_encode)}\n\n")

            async def research():
                async with send:
                    try:
                        result = await finish_copilot(request, body, turn, emit)
                        if isinstance(result, Response):
                            data = json.loads(result.body)
                            await emit("error", data)
                        else:
                            await emit("done", result)
                    except (ValueError, OSError, DatabaseError):
                        log.exception("copilot_stream_failed")
                        await emit("error", {"error": "Исследование прервано. Повторите запрос."})

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(research)
                async with receive:
                    async for event in receive:
                        yield event

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    add("/api/copilot/answer", "POST", copilot_turn, max_body=8192, after=finish_copilot)
    add("/api/copilot/stream", "POST", copilot_turn, max_body=8192, after=stream_copilot)
    model_probe_guard = anyio.Lock()
    model_probe_result = None

    def model_status(_):
        web._require("energy.read")
        return configured_model()

    async def probe_model(_, __, model):
        nonlocal model_probe_result
        key = (model.provider, model.endpoint, model.model)
        async with model_probe_guard:
            if model_probe_result is None or model_probe_result[0] != key or monotonic() - model_probe_result[1] > 30:
                reason = "not_configured" if not model.url else await anyio.to_thread.run_sync(model.check)
                model_probe_result = (key, monotonic(), reason)
            reason = model_probe_result[2]
        return _json({"model": model.model if not reason else None, "status": "available" if not reason else reason})

    add("/api/copilot/model-status", "GET", model_status, after=probe_model)
    add("/api/copilot/model-settings", "GET", model_settings, after=list_model_settings)
    add("/api/copilot/model-settings", "POST", save_model_settings, max_body=2048)
    add("/api/copilot/model-settings/check", "POST", model_from_payload,
        max_body=2048, after=check_model_settings)
    add("/api/copilot/weather", "GET", lambda r: {"days": copilot.weather_reference(
        _param(r, "office_id"), _param(r, "start"), _param(r, "end"),
    )})
    add("/api/copilot/reference/{document}/{section}", "GET", lambda r: PlainTextResponse(
        knowledge.passage(r.path_params["document"], int(r.path_params["section"])),
    ))
    add("/api/copilot/history", "GET", lambda _: history.list())
    add("/api/copilot/history/clear", "POST", lambda _, __: history.clear(), max_body=1024)

    async def finish_financial(request, _, inputs):
        result = await anyio.to_thread.run_sync(
            financial_report, *inputs, limiter=financial_limiter,
        )
        office_ids = {point["id"] for point in inputs[0]}

        def recheck(_):
            if office_ids != {point["id"] for point in web.financial_offices(_query(request))}:
                raise PermissionError("Область доступа изменилась. Обновите отчёт.")
            return result

        async with guard:
            return await anyio.to_thread.run_sync(dispatch, request, recheck, None, False)

    add("/api/financial", "GET", lambda r: web.financial_inputs(_query(r)), after=finish_financial)
    financial_jobs = {}
    financial_tasks = set()

    async def run_financial_job(job, inputs):
        try:
            async with financial_limiter:
                job["status"] = "running"
                job["report"] = await anyio.to_thread.run_sync(financial_report, *inputs)
        except Exception:
            logging.getLogger(__name__).exception("Error calculating financial job")
            job["status"] = "failed"
        else:
            job["status"] = "succeeded"
        finally:
            job["finished"] = monotonic()

    def prepare_financial_job(request, payload):
        if not isinstance(payload, dict) or set(payload) != {"query"} or not isinstance(payload["query"], str):
            raise ValueError("Укажите строку фильтров.")
        query = parse_qs(payload["query"], keep_blank_values=True, max_num_fields=100)
        return web._actor_name(), query, web.financial_inputs(query)

    async def start_financial_job(request, _, pending):
        owner, query, inputs = pending
        now = monotonic()
        for key in list(financial_jobs):
            finished = financial_jobs[key].get("finished")
            if finished is not None and now - finished > 600:
                del financial_jobs[key]
        scope = {point["id"] for point in inputs[0]}
        for key, job in financial_jobs.items():
            if (job["status"] in ("queued", "running") and job["owner"] == owner
                    and job["query"] == query and job["scope"] == scope):
                return _json({"job_id": key, "status": job["status"]}, 202)
        active = sum(job["status"] in ("queued", "running") for job in financial_jobs.values())
        if active >= 8 or len(financial_jobs) >= 64:
            return _reject(429, "Очередь финансовых расчётов заполнена. Повторите запрос позже.")
        key = uuid4().hex
        job = {"owner": owner, "query": query, "scope": scope, "status": "queued"}
        financial_jobs[key] = job
        task = asyncio.create_task(run_financial_job(job, inputs))
        financial_tasks.add(task)
        task.add_done_callback(financial_tasks.discard)
        return _json({"job_id": key, "status": "queued"}, 202)

    def poll_financial_job(request):
        job = financial_jobs.get(_param(request, "job_id"))
        if job is None or job["owner"] != web._actor_name() or (
            job.get("finished") is not None and monotonic() - job["finished"] > 600
        ):
            raise LookupError("Расчёт недоступен. Запустите его повторно.")
        current_scope = {point["id"] for point in web.financial_offices(job["query"])}
        if current_scope != job["scope"]:
            raise PermissionError("Область доступа изменилась. Запустите расчёт повторно.")
        status = job["status"]
        return {"status": status, **({"report": job["report"]} if status == "succeeded" else {})}

    add("/api/financial/jobs", "POST", prepare_financial_job, max_body=8192, after=start_financial_job)
    add("/api/financial/jobs", "GET", poll_financial_job)
    add("/api/home/summary", "GET", lambda r: web.home_summary(_query(r)))

    for path, (filename, content_type) in STATIC_FILES.items():
        page = frontend / _FRONTEND_PAGES[path] if path in _FRONTEND_PAGES else None
        if page is None or not page.is_file():
            page = STATIC_ROOT / filename
        if path in ("/copilot", "/financial", "/geography/import") and not page.is_file():
            add(path, "GET", lambda _: _reject(503, "Соберите интерфейс приложения через npm или Compose."))
            continue
        add(path, "GET", lambda request, page=page, content_type=content_type: FileResponse(
            page, media_type=content_type,
        ), public=path in PUBLIC_PATHS)

    for route, snapshot in (("/geography/pilot.csv", PILOT_PATH), ("/geography/novgorod-additional.csv", ADDITIONAL_PATH)):
        add(route, "GET", lambda _, snapshot=snapshot: FileResponse(
            snapshot, media_type="text/csv", filename=snapshot.name,
        ))
    examples = STATIC_ROOT.parents[1] / "examples" / "import"
    for data_type in ("readings", "measures"):
        for extension, media_type in (("csv", "text/csv"), ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")):
            for variant in ("example", "v2.example", "v2.template"):
                name = f"{data_type}.{variant}.{extension}"
                add(f"/examples/import/{name}", "GET", lambda _, name=name, media_type=media_type: FileResponse(
                    examples / name, media_type=media_type, filename=name,
                ))
    for action in ("preview", "confirm"):
        add(f"/api/map/geo-import/{action}", "POST",
            lambda _, payload, action=action: web.import_geography(payload, confirm=action == "confirm"),
            max_body=2 * 1024 * 1024)

    def qr(request):
        office_id = _param(request, "office_id")
        office = web.registry.get(office_id)
        web._require("registry.read", office)
        origin = public_origin or "http://" + request.headers["host"]
        target = origin + "/passport?" + urlencode({"office_id": office_id})
        image = BytesIO()
        segno.make_qr(target).save(image, kind="png", scale=7, light="white")
        return _binary(image.getvalue(), "image/png")

    def export_import(request):
        token, extension = (request.path_params[name] for name in ("token", "extension"))
        if extension not in ("csv", "xlsx"):
            raise LookupError("Формат выгрузки недоступен.")
        body, content_type = web.export_import(token, extension)
        return _binary(body, content_type, f"energy-report.{extension}")

    def registry_export(request):
        return _binary(web.registry_export(_query(request)), "text/csv; charset=utf-8", "office-registry.csv")

    def sample(request):
        return _binary(web.sample(request.path_params["token"]).encode(),
                       "text/csv; charset=utf-8", "example-readings.csv")

    async def finish_map_layer(request, _, layer):
        if not isinstance(layer, ArchiveResourceLayer):
            return _json(layer)
        try:
            result = await anyio.to_thread.run_sync(layer.calculate, web, limiter=map_layer_limiter)
        except (TypeError, ValueError, OSError, csv.Error, DecimalException, OverflowError) as error:
            return _reject(400, str(error))
        except DatabaseError:
            return _json(_NOT_READY, 503)

        def recheck(r):
            current = infrastructure_layers(web, _query(r))
            if current.result["values"].keys() != result["values"].keys():
                raise PermissionError("Область доступа изменилась. Обновите карту.")
            return result

        async with guard:
            return await anyio.to_thread.run_sync(dispatch, request, recheck, None, False)

    add("/api/map/layers", "GET", lambda r: infrastructure_layers(web, _query(r)), after=finish_map_layer)
    add("/api/session", "GET", lambda _: web.session(), public=True)
    for path, handler in {
        "/api/office-passport": lambda r: web.office_passport(_param(r, "office_id")),
        "/api/office-passport/qr": qr,
        "/api/offices": lambda _: {**web.archive.evidence(), "offices": web.offices},
        "/api/demo/anomalies/options": lambda _: web.diagnosis_options(),
        "/api/demo/simulation/office/options": lambda _: web.simulation_office_options(),
        "/api/demo/simulation/office/assets": lambda r: web.simulation_office_assets(_query(r)),
        "/api/demo/simulation/history": lambda r: web.simulation_runs(_query(r)),
        "/api/demo/simulation/history/{run_id}": lambda r: web.simulation_run(r.path_params["run_id"]),
        "/api/demo/navigation/options": lambda _: web.navigation_options(),
        "/api/demo/infrastructure-map": lambda r: web.infrastructure_overview(_query(r)),
        "/api/demo/infrastructure-map/overuse": lambda r: web.infrastructure_overuse(_query(r)),
        "/api/demo/infrastructure-map/office": lambda r: web.infrastructure_office(_query(r)),
        "/api/map/road-offices": lambda _: web.road_offices(),
        "/api/demo/savings-portfolio/options": lambda _: web.savings_portfolio_options(),
        "/api/operations/offices": lambda _: web.operations_offices(),
        "/api/incidents": lambda r: web.incidents.list(_query(r)),
        "/api/incidents/archive": lambda _: web.incidents.archive_list(),
        "/api/automation": lambda r: web.automation.list(_query(r)),
        "/api/automation/{rule_id}": lambda r: web.automation.details(r.path_params["rule_id"]),
        "/api/operations": lambda r: web.work_list(_query(r)),
        "/api/operations/notifications": lambda r: web.work_notifications(_param(r, "office_id")),
        "/api/operations/templates": lambda r: web.work_templates(_query(r)),
        "/api/operations/{work_id}/photo/{version}": lambda r: _binary(
            web.work_photo(r.path_params["work_id"], int(r.path_params["version"])), "image/jpeg",
        ),
        "/api/operations/{work_id}": lambda r: web.work_card(r.path_params["work_id"]),
        "/api/registry": lambda r: web.registry_list(_query(r)),
        "/api/registry-export": registry_export,
        "/api/registry-configuration": lambda _: web.registry_configuration(),
        "/api/registry-comparison/options": lambda _: web.office_comparison_options(),
        "/api/registry/{office_id}/photo/{photo_id}": lambda r: _binary(
            web.office_photo(r.path_params["office_id"], r.path_params["photo_id"]), "image/jpeg",
        ),
        "/api/registry/{office_id}": lambda r: web.office_card(r.path_params["office_id"]),
        "/api/office-energy": lambda r: web.office_ledger({"office_id": _param(r, "office_id")}),
        "/api/office-energy/receipts": lambda r: web.office_ledger(
            {"office_id": _param(r, "office_id")}, "receipt-history",
        ),
        "/api/reading-options": lambda r: web.reading_options(_query(r)),
        "/api/imports": lambda r: web.saved_imports(_query(r).get("office_id", [""])[0]),
        "/api/imports/{token}/export.{extension}": export_import,
        "/api/imports/{token}": lambda r: web.saved_import(r.path_params["token"]),
        "/api/sample/{token}": sample,
    }.items():
        add(path, "GET", handler)

    if web.auth:
        def login(request, payload):
            token = web.auth.login(payload["username"], payload["password"])
            web.auth.logout(request.cookies.get(SESSION_COOKIE))
            return _json({"authenticated": True}, headers={"Set-Cookie": _cookie(token, web.auth.session_seconds, public_origin)})

        def logout(request, _):
            web.auth.logout(request.cookies.get(SESSION_COOKIE))
            return _json({"authenticated": False}, headers={"Set-Cookie": _cookie("", 0, public_origin)})

        add("/api/auth/login", "POST", login, public=True)
        add("/api/auth/logout", "POST", logout, public=True)

    for path, command in {
        "/api/demo": web.demo, "/api/preview": web.preview, "/api/confirm": web.confirm,
        "/api/registry-configuration/field": web.save_registry_field,
        "/api/registry-configuration/dictionary": web.save_registry_dictionary,
        "/api/registry-comparison": web.compare_office_intensity,
        "/api/registry/photo": web.upload_office_photo,
        "/api/registry/create": web.create_office, "/api/registry/update": web.update_office,
        "/api/registry/geocode": web.registry_geocode,
        "/api/operations/notifications/read": web.read_work_notification,
        "/api/operations/create": web.create_work, "/api/operations/transition": web.transition_work,
        "/api/operations/complete": web.complete_work, "/api/operations/savings": web.work_savings,
        "/api/incidents/register": web.incidents.register, "/api/incidents/work": web.incidents.create_work,
        "/api/demo/anomalies": web.daily_diagnosis,
        "/api/automation/save": web.automation.save, "/api/automation/status": web.automation.set_status,
        "/api/automation/preview": web.automation.preview, "/api/automation/execute": web.automation.execute,
        "/api/operations/template": web.create_template, "/api/operations/template/update": web.update_template,
        "/api/operations/generate": web.generate_work,
        "/api/operations/generate/preview": web.preview_generated_work, "/api/access/users": web.create_user,
        "/api/demo/navigation": web.navigation_compare, "/api/demo/savings-portfolio": web.savings_portfolio,
        "/api/demo/savings-portfolio/measures": web.save_portfolio_measure,
        "/api/demo/savings-portfolio/import/preview": web.preview_portfolio_import,
        "/api/demo/savings-portfolio/import/confirm": web.confirm_portfolio_import,
        "/api/demo/navigation/assign": web.incidents.assign_route,
        "/api/map/route": web.road_route,
        "/api/demo/simulation": web.simulate_staffing, "/api/demo/simulation/aging": web.simulate_aging,
        "/api/demo/simulation/closure": web.simulate_closure, "/api/demo/simulation/crisis": web.simulate_crisis,
        "/api/demo/simulation/modernization": web.simulate_modernization,
        "/api/demo/simulation/monte-carlo": web.simulate_recovery,
        "/api/demo/simulation/history/repeat": web.repeat_simulation,
        "/api/demo/simulation/office": web.simulate_office,
    }.items():
        add(path, "POST", lambda _, payload, command=command: command(payload))

    for command in ("configure", "replace", "tariff", "ocr", "preview", "confirm", "calculate",
                    "receipt-ocr", "receipt-compare"):
        add(f"/api/office-energy/{command}", "POST",
            lambda _, payload, command=command: web.office_ledger(payload, command))

    @api.exception_handler(404)
    async def missing(request, error):
        return _reject(404, "Страница не найдена." if request.method == "GET" else "Команда не найдена.")

    return api


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--metrics-port", type=int, default=os.getenv("PEI_METRICS_PORT", "0"),
                        help="private Prometheus port (0 disables metrics)")
    parser.add_argument("--public-origin", default=os.environ.get("PEI_PUBLIC_ORIGIN"))
    parser.add_argument("--archive", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    parser.add_argument("--archive-db-schema", default=os.environ.get("PEI_ARCHIVE_DB_SCHEMA"))
    parser.add_argument("--archive-dataset-id", default=os.environ.get("PEI_ARCHIVE_DATASET_ID"))
    parser.add_argument("--db-schema", help="PostgreSQL schema (default PEI_DB_SCHEMA or pei_demo)")
    parser.add_argument("--demo-users", action="store_true", help="seed five accounts and require local login")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535 or not 0 <= args.metrics_port <= 65535:
        parser.error("ports must be in the range 0–65535")
    if args.port and args.port == args.metrics_port:
        parser.error("the HTTP and Prometheus ports must differ")
    try:
        demo_env = os.environ.get("PEI_DEMO_USERS", "0")
        if demo_env not in ("0", "1"):
            raise ValueError("PEI_DEMO_USERS должен быть 0 или 1.")
        demo_users = args.demo_users or demo_env == "1"
        public = False
        if args.public_origin is not None:
            origin = urlsplit(args.public_origin)
            if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username is not None
                    or args.public_origin != f"{origin.scheme}://{origin.netloc}"):
                raise ValueError("--public-origin должен содержать схему, хост и необязательный порт.")
            _ = origin.port
            try:
                public = not ip_address(origin.hostname).is_loopback
            except ValueError:
                public = origin.hostname != "localhost"
            if public and origin.scheme != "https":
                raise ValueError("Для внешнего стенда требуется HTTPS.")
            if public and demo_users:
                raise ValueError("Для внешнего стенда установите PEI_DEMO_USERS=0.")
        elif args.bind != "127.0.0.1":
            raise ValueError("Для внешней привязки укажите --public-origin.")
        database = Database(schema=args.db_schema)
        if bool(args.archive_db_schema) != bool(args.archive_dataset_id):
            raise ValueError("Для PostgreSQL-архива укажите схему и идентификатор набора.")
        source = (PostgresArchiveSource(Database(dsn=database.dsn, schema=args.archive_db_schema),
                                        args.archive_dataset_id) if args.archive_db_schema else None)
        archive_reader = DemoArchive(source=source) if source is not None else DemoArchive(args.archive)
        with archive_reader as archive:
            web = WebDemo(archive, database, demo_users=demo_users, public=public,
                          admin_password=os.environ.get("PEI_BOOTSTRAP_ADMIN_PASSWORD"))
            metrics_server = None
            try:
                metrics = Metrics() if args.metrics_port else None
                app = create_app(web, args.public_origin, metrics=metrics)
                if metrics is not None:
                    metrics_server = metrics.serve(args.bind, args.metrics_port)
                config = uvicorn.Config(app, host=args.bind, port=args.port,
                                        proxy_headers=False, access_log=False, workers=1)
                with config.bind_socket() as socket:
                    print(args.public_origin or f"http://127.0.0.1:{socket.getsockname()[1]}", flush=True)
                    uvicorn.Server(config).run(sockets=[socket])
            finally:
                if metrics_server is not None:
                    metrics_server.shutdown()
                    metrics_server.server_close()
                web.close()
    except (OSError, ValueError, DatabaseError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
