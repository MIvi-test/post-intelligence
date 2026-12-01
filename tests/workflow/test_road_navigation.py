import unittest
from http.client import IncompleteRead
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch

from demo.road_routing import RoadRouting, RoadRoutingInputError, RoadRoutingUnavailable


class OrderedRoadRouteTests(unittest.TestCase):
    def test_osrm_distinguishes_unroutable_points_from_failed_upstream(self):
        url = "http://osrm:5000"
        with patch.dict("os.environ", {"PEI_OSRM_URL": url}):
            routing = RoadRouting()
        for error, expected in (
            (HTTPError(url, 400, "Bad Request", {}, BytesIO(b'{"code":"NoSegment"}')), RoadRoutingInputError),
            (HTTPError(url, 503, "Unavailable", {}, BytesIO(b'{"code":"NoRoute"}')), RoadRoutingUnavailable),
            (HTTPError(url, 400, "Bad Request", {}, BytesIO(b'{"code":"Ok"}')), RoadRoutingUnavailable),
            (IncompleteRead(b'{"code"'), RoadRoutingUnavailable),
        ):
            with self.subTest(error=error), patch("demo.road_routing.urlopen", side_effect=error):
                with self.assertRaises(expected):
                    routing._request("/table/v1/driving/31,58;31.3,58.1")

    def test_invalid_fallback_template_keeps_local_map_available(self):
        with patch.dict("os.environ", {"PEI_OSM_TILE_URL": "http://example.test/{z}/{x}/{y}.png"}):
            routing = RoadRouting()
        self.assertIsNone(routing.tile_url)
        self.assertIsNone(routing.tile_origin)
        self.assertIn("PEI_OSM_TILE_URL", routing.tile_error)

    def test_planned_order_is_sent_to_road_service(self):
        routing = RoadRouting()
        routing.routing_enabled = True
        points = [{"id": "base", "lat": 58.0, "lon": 31.0},
                  {"id": "b", "lat": 58.1, "lon": 31.1},
                  {"id": "a", "lat": 58.2, "lon": 31.2}]
        response = {"routes": [{"duration": 60, "distance": 1000,
                               "geometry": {"type": "LineString", "coordinates": [[31, 58], [31.2, 58.2]]}}]}
        with patch.object(routing, "_request", return_value=response) as request:
            result = routing.route(points, preserve_order=True)
        self.assertIn("31.0000000,58.0000000;31.1000000,58.1000000;31.2000000,58.2000000", request.call_args.args[0])
        self.assertEqual(result["office_ids"], ["base", "b", "a"])
        self.assertEqual(result["geometry"], response["routes"][0]["geometry"])

    def test_dispatch_path_includes_base_and_eight_visits_with_return(self):
        routing = RoadRouting()
        routing.routing_enabled = True
        points = [{"id": str(index), "lat": 58.0 + index / 100, "lon": 31.0} for index in range(8)]
        points.append(points[0])
        response = {"routes": [{"duration": 60, "distance": 1000,
                               "geometry": {"type": "LineString", "coordinates": [[31, 58], [31, 58.07], [31, 58]]}}]}
        with patch.object(routing, "_request", return_value=response):
            result = routing.route(points, preserve_order=True)
        self.assertEqual(result["office_ids"], [str(index) for index in range(8)] + ["0"])

    def test_invalid_geometry_is_not_returned(self):
        routing = RoadRouting()
        routing.routing_enabled = True
        points = [{"id": "a", "lat": 58.0, "lon": 31.0}, {"id": "b", "lat": 59.0, "lon": 32.0}]
        with patch.object(routing, "_request", return_value={"routes": [{"duration": 2, "distance": 1, "geometry": {"type": "LineString", "coordinates": []}}]}):
            with self.assertRaises(RoadRoutingUnavailable):
                routing.route(points, preserve_order=True)
