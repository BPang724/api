from unittest import TestCase

from fastapi.testclient import TestClient

from app import main


class ApiFormatTests(TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.app)

    def test_health_endpoint(self) -> None:
        response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_items_endpoint_is_documented_in_openapi(self) -> None:
        response = self.client.get("/api/openapi.json")

        self.assertEqual(response.status_code, 200)
        operation = response.json()["paths"]["/api/items"]["post"]
        request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual(request_schema["$ref"], "#/components/schemas/Item")

        item_schema = response.json()["components"]["schemas"]["Item"]
        self.assertIn("name", item_schema["properties"])
        self.assertIn("price", item_schema["properties"])

    def test_items_endpoint_validates_data_format(self) -> None:
        valid_response = self.client.post(
            "/api/items",
            json={"name": "Notebook", "price": 120.5},
        )
        invalid_response = self.client.post(
            "/api/items",
            json={"name": "Notebook", "price": "not-a-number"},
        )

        self.assertEqual(valid_response.status_code, 200)
        self.assertEqual(
            valid_response.json(),
            {"name": "Notebook", "price": 120.5},
        )
        self.assertEqual(invalid_response.status_code, 422)
