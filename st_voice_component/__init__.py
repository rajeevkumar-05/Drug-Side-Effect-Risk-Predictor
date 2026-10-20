from pathlib import Path
import streamlit.components.v1 as components

_voice = components.declare_component("medicine_voice", path=str(Path(__file__).parent / "frontend"))


def voice_component(key="medicine_voice"):
    value = _voice(key=key, default={"transcript": "", "is_final": False, "supported": True})
    return value if isinstance(value, dict) else {"transcript": "", "is_final": False, "supported": False}
