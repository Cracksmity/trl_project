"""Normalize strategy class names to portfolio display names (analytics, lifecycle)."""


def strategy_display_name(raw_name: str) -> str:
    if not raw_name:
        return "UserStrategy"
    name = str(raw_name).replace("_", " ").strip()
    if name.endswith("Strategy") and len(name) > len("Strategy"):
        name = name[:-8]
    return name.strip() or "UserStrategy"
