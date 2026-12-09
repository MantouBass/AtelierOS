"""Read-only native display bridge; never multiply Windows DPI into application scale."""


class DesktopDisplay:
    def __init__(self):
        self._window = None

    def display_context(self):
        result = {'host':'pywebview','native_zoom_known':False,'native_zoom':1.0}
        try:
            from System import Func, Double
            native = self._window.native
            zoom = float(native.Invoke(Func[Double](lambda: native.webview.ZoomFactor)))
            if 0.1 <= zoom <= 10:
                result.update(native_zoom_known=True, native_zoom=zoom)
        except Exception:
            # Unsupported host or an uninitialised WebView: fixed frontend scale.
            pass
        return result
