"""Nạp const + parser mà không cần cài Home Assistant (stub `dt_util`)."""
import importlib.util
import sys
import types
from datetime import timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=7))
COMPONENT = Path(__file__).parents[1] / "custom_components" / "nchmf"

dt_stub = types.ModuleType("homeassistant.util.dt")
dt_stub.start_of_local_day = lambda d: d.replace(
    hour=0, minute=0, second=0, microsecond=0, tzinfo=TZ
)
util_stub = types.ModuleType("homeassistant.util")
util_stub.dt = dt_stub
sys.modules["homeassistant"] = types.ModuleType("homeassistant")
sys.modules["homeassistant.util"] = util_stub
sys.modules["homeassistant.util.dt"] = dt_stub

package = types.ModuleType("nchmf")
package.__path__ = [str(COMPONENT)]
sys.modules["nchmf"] = package

for name in ("const", "parser"):
    spec = importlib.util.spec_from_file_location(
        f"nchmf.{name}", COMPONENT / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
