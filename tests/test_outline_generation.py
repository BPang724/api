import json
import os
from urllib.error import HTTPError
from unittest import TestCase
from unittest.mock import MagicMock, patch

from services.outline_generation import (
    OutlineGenerationError,
    generate_outline_sections,
)


class OutlineGenerationTests(TestCase):
    def test_retries_http_503_then_returns_the_generated_section(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "title": "Section",
                        "summary": "Summary",
                    }),
                },
            }],
        }).encode()
        errors = [
            HTTPError(
                "https://llm.example/v1/chat/completions",
                503,
                "Service Unavailable",
                None,
                None,
            )
            for _ in range(2)
        ]
        environment = {
            "OUTLINE_MODELS": "gemini-3.8-flash",
            "OPENAI_COMPATIBLE_BASE_URL": "https://llm.example/v1",
            "OPENAI_COMPATIBLE_API_KEY": "test-key",
        }
        with (
            patch.dict(os.environ, environment),
            patch(
                "services.outline_generation.urlopen",
                side_effect=[*errors, response],
            ) as open_url,
            patch("services.outline_generation.time.sleep") as sleep,
        ):
            sections = generate_outline_sections(
                model="gemini-3.8-flash",
                prompt="Summarize clearly.",
                ground_truth=[0],
                duration_sec=100,
                transcript_segments=[],
            )

        self.assertEqual(sections[0]["title"], "Section")
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [1, 2],
        )

    def test_returns_service_unavailable_after_three_http_503_responses(self) -> None:
        errors = [
            HTTPError(
                "https://llm.example/v1/chat/completions",
                503,
                "Service Unavailable",
                None,
                None,
            )
            for _ in range(3)
        ]
        environment = {
            "OUTLINE_MODELS": "gemini-3.8-flash",
            "OPENAI_COMPATIBLE_BASE_URL": "https://llm.example/v1",
            "OPENAI_COMPATIBLE_API_KEY": "test-key",
        }
        with (
            patch.dict(os.environ, environment),
            patch(
                "services.outline_generation.urlopen",
                side_effect=errors,
            ) as open_url,
            patch("services.outline_generation.time.sleep") as sleep,
        ):
            with self.assertRaises(OutlineGenerationError) as raised:
                generate_outline_sections(
                    model="gemini-3.8-flash",
                    prompt="Summarize clearly.",
                    ground_truth=[0],
                    duration_sec=100,
                    transcript_segments=[],
                )

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("HTTP 503", str(raised.exception))
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [1, 2],
        )

    def test_calls_openai_compatible_api_per_ground_truth_interval(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "title": "Section",
                        "summary": "Summary",
                    }),
                },
            }],
        }).encode()
        environment = {
            "OUTLINE_MODELS": "gemini-3.8-flash",
            "OPENAI_COMPATIBLE_BASE_URL": "https://llm.example/v1",
            "OPENAI_COMPATIBLE_API_KEY": "test-key",
        }
        with (
            patch.dict(os.environ, environment),
            patch(
                "services.outline_generation.urlopen",
                return_value=response,
            ) as open_url,
        ):
            sections = generate_outline_sections(
                model="gemini-3.8-flash",
                prompt="Summarize clearly.",
                ground_truth=[0, 50],
                duration_sec=100,
                transcript_segments=[
                    {
                        "start_sec": 10,
                        "end_sec": 20,
                        "text": "First interval text",
                    },
                    {
                        "start_sec": 60,
                        "end_sec": 70,
                        "text": "Second interval text",
                    },
                ],
            )

        self.assertEqual(len(sections), 2)
        self.assertEqual(open_url.call_count, 2)
        request_payload = json.loads(open_url.call_args_list[0].args[0].data)
        self.assertEqual(request_payload["model"], "gemini-3.8-flash")
        self.assertIn(
            "First interval text",
            request_payload["messages"][1]["content"],
        )
        self.assertNotIn(
            "Second interval text",
            request_payload["messages"][1]["content"],
        )

    def test_rejects_empty_ground_truth_before_network_call(self) -> None:
        with patch("services.outline_generation.urlopen") as open_url:
            with self.assertRaises(OutlineGenerationError) as raised:
                generate_outline_sections(
                    model="gemini-3.8-flash",
                    prompt="Summarize.",
                    ground_truth=[],
                    duration_sec=100,
                    transcript_segments=[],
                )

        self.assertEqual(raised.exception.status_code, 422)
        open_url.assert_not_called()

    def test_missing_llm_configuration_is_reported_without_network_call(self) -> None:
        environment = {
            "OUTLINE_MODELS": "gemini-3.8-flash",
            "OPENAI_COMPATIBLE_BASE_URL": "",
            "OPENAI_COMPATIBLE_API_KEY": "",
        }
        with (
            patch.dict(os.environ, environment),
            patch("services.outline_generation.urlopen") as open_url,
        ):
            with self.assertRaises(OutlineGenerationError) as raised:
                generate_outline_sections(
                    model="gemini-3.8-flash",
                    prompt="Summarize.",
                    ground_truth=[0],
                    duration_sec=100,
                    transcript_segments=[],
                )

        self.assertEqual(raised.exception.status_code, 503)
        open_url.assert_not_called()
