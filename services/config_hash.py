import hashlib
import json
import math
from collections.abc import Mapping
from typing import TypeAlias

JsonValue: TypeAlias = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)
MAX_SAFE_INTEGER = 9_007_199_254_740_991


def _number_text(value: int | float) -> str:
    if isinstance(value, bool):
        raise TypeError("Boolean values are not numbers in config hashes.")
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise ValueError("Integer is outside the JavaScript safe range.")
        return str(value)
    if not math.isfinite(value):
        raise ValueError("Config numbers must be finite.")
    if value == 0:
        return "0"
    if value.is_integer() and abs(value) > MAX_SAFE_INTEGER:
        raise ValueError("Integer is outside the JavaScript safe range.")

    text = repr(value).lower()
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    mantissa, separator, exponent_text = text.partition("e")
    exponent = int(exponent_text) if separator else 0
    integer, dot, fraction = mantissa.partition(".")
    digits = integer + (fraction if dot else "")
    decimal_position = len(integer) + exponent
    digits = digits.lstrip("0") or "0"
    leading_zeroes = len(integer + (fraction if dot else "")) - len(
        (integer + (fraction if dot else "")).lstrip("0")
    )
    decimal_position -= leading_zeroes
    digits = digits.rstrip("0") or "0"

    if decimal_position <= 0:
        return sign + "0." + ("0" * -decimal_position) + digits
    if decimal_position >= len(digits):
        return sign + digits + ("0" * (decimal_position - len(digits)))
    return sign + digits[:decimal_position] + "." + digits[decimal_position:]


def canonical_config_json(value: JsonValue) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _number_text(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, list):
        return "[" + ",".join(canonical_config_json(item) for item in value) + "]"
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) or not key.isascii() for key in value):
            raise ValueError("Config object keys must be ASCII strings.")
        parts = (
            json.dumps(key, ensure_ascii=False) + ":" + canonical_config_json(value[key])
            for key in sorted(value)
        )
        return "{" + ",".join(parts) + "}"
    raise TypeError(f"Unsupported config value type: {type(value).__name__}")


def experiment_config(
    *,
    schema_version: str,
    video_source: str,
    tolerance_seconds: int | float,
    pre_scan: Mapping[str, JsonValue],
    frame_detection: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    return {
        "schema_version": schema_version,
        "video_source": video_source,
        "tolerance_seconds": tolerance_seconds,
        "pre_scan": dict(pre_scan),
        "frame_detection": dict(frame_detection),
    }


def compute_config_hash(config: Mapping[str, JsonValue]) -> str:
    expected_keys = {
        "schema_version",
        "video_source",
        "tolerance_seconds",
        "pre_scan",
        "frame_detection",
    }
    if set(config) != expected_keys:
        raise ValueError("Config hash input has an unexpected shape.")
    canonical = canonical_config_json(dict(config))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

