"""Road routing through a configured OSRM instance and OR-Tools.

RoadRoutingInputError is a client error (HTTP 400/422); RoadRoutingUnavailable
means OSRM is unavailable or returned an invalid response (HTTP 502/503).
The dataset label is operator-supplied provenance, not proof of map freshness.
"""

import json
import math
import os
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ortools.constraint_solver import pywrapcp, routing_enums_pb2


class RoadRoutingInputError(ValueError):
    """Invalid points or no drivable route between them."""


class RoadRoutingUnavailable(RuntimeError):
    """Routing service is disabled, unreachable, or sent an invalid response."""


class RoadRouting:
    def __init__(self):
        self._url = os.environ.get("PEI_OSRM_URL", "").strip().rstrip("/")
        self.dataset = os.environ.get("PEI_OSRM_DATASET", "OSRM").strip() or "OSRM"
        self.tile_url = os.environ.get("PEI_OSM_TILE_URL", "").strip() or None
        self.tile_error = None
        try:
            self.tile_origin = self._validate_tiles(self.tile_url)
        except ValueError as error:
            self.tile_url = self.tile_origin = None
            self.tile_error = str(error)
        self.routing_enabled = bool(self._url)
        if self._url:
            parsed = urlsplit(self._url)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError("PEI_OSRM_URL must be an HTTP(S) base URL without credentials, query or fragment")

    @staticmethod
    def _validate_tiles(template):
        if template is None:
            return None
        if not all(token in template for token in ("{z}", "{x}", "{y}")):
            raise ValueError("PEI_OSM_TILE_URL должен содержать {z}, {x} и {y}.")
        if template.startswith("/") and not template.startswith("//") and "\\" not in template:
            return None
        parsed = urlsplit(template)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or any(char in parsed.netloc for char in "; \t\r\n\\{}")):
            raise ValueError("PEI_OSM_TILE_URL должен быть относительным путём или доверенным HTTPS-источником.")
        return f"https://{parsed.netloc}"

    def _request(self, path):
        error_message = "Сервис дорожной маршрутизации недоступен."
        input_codes = ("NoSegment", "NoRoute", "NoTable")
        try:
            req = Request(self._url + path, headers={"Accept": "application/json"})
            with urlopen(req, timeout=10) as response:
                payload = json.load(response)
        except HTTPError as exc:
            # OSRM may return its structured NoSegment/NoRoute errors as HTTP 400.
            with exc:
                if exc.code != 400:
                    raise RoadRoutingUnavailable(error_message) from exc
                try:
                    payload = json.load(exc)
                except (HTTPException, OSError, ValueError):
                    raise RoadRoutingUnavailable(error_message) from exc
            if not isinstance(payload, dict) or payload.get("code") not in input_codes:
                raise RoadRoutingUnavailable(error_message) from exc
        except (HTTPException, OSError, ValueError) as exc:
            raise RoadRoutingUnavailable(error_message) from exc
        if not isinstance(payload, dict):
            raise RoadRoutingUnavailable("OSRM вернул некорректный ответ.")
        if payload.get("code") in input_codes:
            raise RoadRoutingInputError("Для выбранных точек дорожный маршрут недоступен.")
        if payload.get("code") != "Ok":
            raise RoadRoutingUnavailable("OSRM вернул ошибку.")
        return payload

    def route(self, offices, *, preserve_order=False):
        if not self.routing_enabled:
            raise RoadRoutingUnavailable("Сервис OSRM не настроен.")
        max_points = 9 if preserve_order else 8
        if not isinstance(offices, list) or not 2 <= len(offices) <= max_points:
            raise RoadRoutingInputError(f"Выберите от 2 до {max_points} точек.")
        ids, coords = [], []
        for office in offices:
            if not isinstance(office, dict):
                raise RoadRoutingInputError("Некорректная точка маршрута.")
            ident, lat, lon = office.get("id"), office.get("lat"), office.get("lon")
            if (not isinstance(ident, str) or not ident.strip() or (not preserve_order and ident in ids)
                    or isinstance(lat, bool) or isinstance(lon, bool)
                    or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float))
                    or not math.isfinite(lat) or not math.isfinite(lon)
                    or not -90 <= lat <= 90 or not -180 <= lon <= 180):
                raise RoadRoutingInputError("Некорректные или повторяющиеся точки маршрута.")
            if not preserve_order and (lon, lat) in coords:
                raise RoadRoutingInputError("Точки маршрута должны иметь разные координаты.")
            ids.append(ident)
            coords.append((lon, lat))
        points = ";".join(f"{lon:.7f},{lat:.7f}" for lon, lat in coords)
        radiuses = ";".join(["1000"] * len(coords))
        if preserve_order:
            if len(set(coords)) == 1:
                raise RoadRoutingInputError("Все работы находятся в одной точке.")
            return self._ordered_route(ids, coords, list(range(len(ids))), radiuses)
        matrix = self._request(f"/table/v1/driving/{points}?annotations=duration&radiuses={radiuses}").get("durations")
        n = len(ids)
        if (not isinstance(matrix, list) or len(matrix) != n or
                any(not isinstance(row, list) or len(row) != n for row in matrix)):
            raise RoadRoutingUnavailable("OSRM вернул некорректную матрицу времени.")
        for row in matrix:
            for value in row:
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                          or not math.isfinite(value) or value < 0 or value > 1e9):
                    raise RoadRoutingUnavailable("OSRM вернул некорректную матрицу времени.")
        manager = pywrapcp.RoutingIndexManager(n, 1, [0], [n - 1])
        routing = pywrapcp.RoutingModel(manager)
        def cost(a, b):
            value = matrix[manager.IndexToNode(a)][manager.IndexToNode(b)]
            return int(round(value * 1000)) if value is not None else 10**15
        # Unreachable arcs are forbidden, not merely expensive.
        for a in range(n - 1):
            for b in range(1, n):
                if a != b and matrix[a][b] is None:
                    source = manager.NodeToIndex(a)
                    target = routing.End(0) if b == n - 1 else manager.NodeToIndex(b)
                    routing.NextVar(source).RemoveValue(target)
        callback = routing.RegisterTransitCallback(cost)
        routing.SetArcCostEvaluatorOfAllVehicles(callback)
        params = pywrapcp.DefaultRoutingSearchParameters()
        params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
        params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GREEDY_DESCENT
        params.time_limit.seconds = 2
        solution = routing.SolveWithParameters(params)
        if not solution:
            raise RoadRoutingInputError("Для выбранных точек дорожный маршрут недоступен.")
        order, index = [], routing.Start(0)
        while not routing.IsEnd(index):
            order.append(manager.IndexToNode(index))
            index = solution.Value(routing.NextVar(index))
        order.append(manager.IndexToNode(index))
        if any(matrix[a][b] is None for a, b in zip(order, order[1:])):
            raise RoadRoutingInputError("Для выбранных точек дорожный маршрут недоступен.")
        return self._ordered_route(ids, coords, order, radiuses)

    def _ordered_route(self, ids, coords, order, radiuses):
        ordered_points = ";".join(f"{coords[i][0]:.7f},{coords[i][1]:.7f}" for i in order)
        routes = self._request(f"/route/v1/driving/{ordered_points}?overview=full&geometries=geojson&radiuses={radiuses}").get("routes")
        try:
            route = routes[0]
            duration, distance, geometry = route["duration"], route["distance"], route["geometry"]
            coordinates = geometry["coordinates"]
            if (geometry["type"] != "LineString" or not isinstance(coordinates, list) or len(coordinates) < 2
                    or any(not isinstance(p, list) or len(p) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in p) for p in coordinates)
                    or any(not -180 <= p[0] <= 180 or not -90 <= p[1] <= 90 for p in coordinates)
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in (duration, distance))):
                raise ValueError
        except (TypeError, KeyError, IndexError, ValueError):
            raise RoadRoutingUnavailable("OSRM вернул некорректную геометрию маршрута.") from None
        return {"office_ids": [ids[i] for i in order], "minutes": duration / 60,
                "distance_km": distance / 1000, "geometry": geometry,
                "source": {"id": "osrm", "label": self.dataset}}
