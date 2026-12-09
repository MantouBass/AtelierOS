from .transport import Transport


def check_connection(connection: dict, *, models: bool = False) -> dict:
    http = Transport(connection)
    try:
        if connection["kind"] == "comfyui":
            data = http.json("GET", "/system_stats", timeout=(5, 10))
            if "system" not in data and "devices" not in data:
                raise ValueError("该地址没有返回 ComfyUI 系统信息")
            return {"ok": True, "models": [], "message": "ComfyUI 可访问；请继续检查所选工作流，尚未运行 GPU 推理"}
        if not connection.get("api_key"):
            raise ValueError("在线 API 尚未配置密钥，请保存新密钥后再检查")
        if connection["protocol"] == "dashscope_images":
            # Native DashScope image API has no compatible model-list endpoint.
            return {"ok": False, "models": [], "message": "DashScope 原生图像接口没有此模型列表检查。配置已保存，但密钥/生成权限需小样实测；此处不发送收费请求。"}
        data = http.json("GET", "/models", timeout=(5, 15))
        items = data.get("data")
        if not isinstance(items, list):
            raise ValueError("模型列表格式不兼容，可手填模型名称；生成权限尚未验证")
        ids = sorted({str(m["id"]) for m in items if isinstance(m, dict) and m.get("id")})
        return {"ok": True, "models": ids[:1000], "message": f"接口与密钥可访问模型列表（{len(ids)} 项）；不代表所选模型具有生成权限"}
    finally:
        http.close()
