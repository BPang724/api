import os


def experiment_object_ids_enabled() -> bool:
    value = os.getenv("EXPERIMENT_OBJECT_IDS", "false").strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError("EXPERIMENT_OBJECT_IDS must be true or false")
    return value == "true"


def outline_object_ids_enabled() -> bool:
    value = os.getenv("OUTLINE_OBJECT_IDS", "false").strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError("OUTLINE_OBJECT_IDS must be true or false")
    return value == "true"
