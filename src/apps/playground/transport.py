"""Bounded HTTP transport; credentials are never included in public errors."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit
import os
import re
import requests
from ... import network_policy


class Transport:
    def __init__(self, connection: dict):
        self.connection = connection
        self.base_url = connection["base_url"].rstrip("/")
        self._check_demo_url(self.base_url)
        self.session = requests.Session()
        self.session.trust_env = False

    def request(self, method: str, path: str, *, authenticated: bool = True, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if authenticated and self.connection.get("api_key"):
            headers["Authorization"] = "Bearer " + self.connection["api_key"]
        try:
            kwargs['proxies'] = network_policy.proxies_for(self.base_url + path)
            response = self.session.request(method, self.base_url + path, headers=headers, timeout=kwargs.pop("timeout", (10, 120)), allow_redirects=False, **kwargs)
        except requests.Timeout:
            raise ValueError("接口请求超时。请先核对服务端任务，避免重复提交产生费用") from None
        except requests.RequestException:
            raise ValueError("无法连接接口，请检查服务地址、网络环境和代理设置") from None
        if not response.ok or response.is_redirect:
            if self.connection.get("kind") == "comfyui" and path == "/prompt" and response.status_code == 400:
                # Only structured node IDs / error types; never persist reflected input values.
                try: errors=response.json().get("node_errors",{})
                except (ValueError,AttributeError): errors={}
                details=[]
                labels={"value_bigger_than_max":"数值超过上限","value_smaller_than_min":"数值低于下限","value_not_in_list":"所选模型或选项不存在","required_input_missing":"缺少必需输入","return_type_mismatch":"节点连接类型不匹配"}
                if isinstance(errors,dict):
                    for ident, entry in list(errors.items())[:8]:
                        if not re.fullmatch(r"[\w-]{1,80}",str(ident)) or not isinstance(entry,dict):continue
                        items=entry.get("errors",[])
                        if isinstance(items,list):
                            for error in items[:3]:
                                if not isinstance(error,dict):continue
                                reason=labels.get(error.get("type"),"节点输入验证失败")
                                details.append(f"节点 {ident}：{reason}")
                raise ValueError("ComfyUI 拒绝工作流（HTTP 400）："+("；".join(details) or "请在工作流管理中预检节点输入")+"。未自动重试")
            hints = {401: "密钥无效或未配置", 403: "没有权限或余额不足", 404: "接口路径不存在或该协议不受支持", 429: "请求限流或额度不足"}
            raise ValueError(f"接口返回 HTTP {response.status_code}：{hints.get(response.status_code, '请查看服务商或 ComfyUI 的运行日志')}（未自动重试）")
        return response

    def json(self, method: str, path: str, **kwargs) -> dict:
        response = self.request(method, path, **kwargs)
        try:
            result = response.json()
        except ValueError:
            raise ValueError("接口未返回 JSON，请检查 API 根地址和请求格式") from None
        if not isinstance(result, dict):
            raise ValueError("接口返回格式不受支持，需要 JSON 对象")
        return result

    def download(self, url: str, target: Path, *, max_bytes: int = 256 * 1024 * 1024):
        self._check_demo_url(url)
        parsed = urlsplit(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("结果下载地址无效")
        # Do not forward provider credentials to signed/CDN result URLs or redirects.
        try:
            with self.session.get(url, timeout=(10, 120), stream=True, allow_redirects=False,
                                  proxies=network_policy.proxies_for(url)) as response:
                if not response.ok or response.is_redirect:
                    raise ValueError(f"结果下载失败（HTTP {response.status_code}），请从服务端取回结果")
                self.write_stream(response, target, max_bytes=max_bytes)
        except requests.RequestException:
            raise ValueError("结果下载中断，请从服务端取回结果；未自动重新生成") from None

    @staticmethod
    def write_stream(response, target: Path, *, max_bytes: int = 256 * 1024 * 1024):
        size = 0
        temp = target.with_suffix(target.suffix + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with temp.open("wb") as file:
                for chunk in response.iter_content(1024 * 128):
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError("结果超过单文件下载限制，请手动取回")
                    file.write(chunk)
            if not size:
                raise ValueError("接口返回空文件，未记作成功")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)

    def close(self):
        self.session.close()

    @staticmethod
    def _check_demo_url(url: str):
        if os.getenv("SCRIPT_TOOLBOX_DEMO") == "1":
            parsed = urlsplit(url)
            if parsed.hostname != "127.0.0.1" or parsed.port != int(os.getenv("SCRIPT_TOOLBOX_MOCK_PORT", "17659")):
                raise ValueError("当前是模拟体验，只能访问本机模拟服务，不能连接真实模型")
