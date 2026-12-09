/**
 * Script Toolbox · 节点编号显示扩展（ComfyUI 前端可选扩展）
 *
 * 在每个节点的标题栏右对齐绘制它真实的 `#节点ID`，让本软件「节点编号与连接」
 * 面板里的编号能直接对上 ComfyUI 画布。编号始终取自节点自身的 id，绝不使用排序序号。
 *
 * 边界（务必保持）：
 * - 只读绘制：不修改图的 JSON、节点 id、连线或 _meta.title；
 * - 默认关闭：只有用户在 ComfyUI 设置里显式打开「显示节点编号（#ID）」才会绘制；
 * - 不上传、不联网、不写文件；用户的 ComfyUI 是否已有原生编号显示开关未经核实，
 *   本扩展不对此做任何断言。
 *
 * 用法（手动放置，本软件绝不自动安装）：
 *   把本文件放到你的 ComfyUI 前端扩展目录（不同版本位置不同），重启前端后
 *   在设置中打开「显示节点编号（#ID）」。若你的版本不自动加载该文件，
 *   可以在浏览器控制台执行：
 *     const m = await import('/comfyui/script-toolbox-node-id.js 转成的可达地址');
 *     m.createNodeIdExtension(window.app);
 *   具体以你的 ComfyUI 版本文档为准。
 */

/** Create and register the extension on a ComfyUI app instance. Pure: touches
 *  only the given app, returns the setting id so hosts can toggle it. */
export function createNodeIdExtension(app) {
  if (!app || typeof app.registerExtension !== 'function') {
    throw new Error('createNodeIdExtension 需要一个 ComfyUI app 实例');
  }
  const SETTING_ID = 'ScriptToolbox.NodeIdOverlay';
  const settingsApi = app.ui && app.ui.settings ? app.ui.settings : null;
  const isEnabled = () => {
    try {
      // Default OFF: only an explicit true from the user's setting enables drawing.
      return settingsApi && typeof settingsApi.getSettingValue === 'function'
        ? settingsApi.getSettingValue(SETTING_ID) === true
        : false;
    } catch {
      return false;
    }
  };
  if (settingsApi && typeof settingsApi.addSetting === 'function') {
    settingsApi.addSetting({
      id: SETTING_ID,
      name: '显示节点编号（#ID，来自 Script Toolbox）',
      type: 'boolean',
      defaultValue: false,
    });
  }
  app.registerExtension({
    name: 'ScriptToolbox.NodeIdOverlay',
    beforeRegisterNodeDef(nodeType) {
      const previous = nodeType.prototype.onDrawForeground;
      nodeType.prototype.onDrawForeground = function (ctx) {
        if (typeof previous === 'function') previous.apply(this, arguments);
        if (!isEnabled()) return;
        if (!ctx || typeof ctx.fillText !== 'function') return;
        if (this.id === undefined || this.id === null || this.id === '') return;
        const text = '#' + String(this.id);
        ctx.save();
        try {
          const titleHeight = (typeof LiteGraph !== 'undefined' && LiteGraph.NODE_TITLE_HEIGHT) || 24;
          const width = (this.size && this.size[0]) || this.width || 0;
          ctx.font = 'bold 12px Monospace';
          ctx.textAlign = 'right';
          ctx.textBaseline = 'alphabetic';
          ctx.fillStyle = 'rgba(150,150,150,0.95)';
          ctx.fillText(text, width - 6, -titleHeight + 15);
        } finally {
          ctx.restore();
        }
      };
    },
  });
  return { settingId: SETTING_ID, isEnabled };
}

// Self-install only when this file is actually loaded by a ComfyUI page. The
// specifier is built at runtime so neither Vite nor vitest tries to resolve it
// statically; outside ComfyUI the import simply fails and stays inert.
(async () => {
  try {
    const specifier = '/scripts/' + 'app.js';
    const module = await import(/* @vite-ignore */ specifier);
    const host = (module && module.app) || (typeof window !== 'undefined' && window.app);
    if (host && typeof host.registerExtension === 'function') createNodeIdExtension(host);
  } catch {
    /* Not a ComfyUI page (e.g. tests, this software's own frontend): stay inert. */
  }
})();
