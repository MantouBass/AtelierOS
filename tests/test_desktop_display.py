from types import SimpleNamespace
import sys

from src.desktop_display import DesktopDisplay


def test_unknown_host_does_not_claim_a_native_zoom_measurement():
    bridge=DesktopDisplay()
    assert bridge.display_context()=={'host':'pywebview','native_zoom_known':False,'native_zoom':1.0}


def test_native_bridge_reads_zoom_factor_without_reading_dpi(monkeypatch):
    class Delegate:
        def __class_getitem__(cls,_):return lambda fn:fn
    monkeypatch.setitem(sys.modules,'System',SimpleNamespace(Func=Delegate,Double=float))
    bridge=DesktopDisplay()
    bridge._window=SimpleNamespace(native=SimpleNamespace(Invoke=lambda fn:fn(),webview=SimpleNamespace(ZoomFactor=1.5)))
    assert bridge.display_context()=={'host':'pywebview','native_zoom_known':True,'native_zoom':1.5}
