/** Product version matches src/runtime.py; package metadata is not the app version. */
export const APP_NAME = 'AtelierOS';
export const APP_VERSION = 'v0.5.0';

export function frontendBuildInfo(mode: string | undefined = process.env.NODE_ENV) {
  if (mode === 'production') return {modeLabel: '正式构建版', pageLabel: '静态页面与浏览器交互'};
  if (mode === 'development') return {modeLabel: '本地开发版', pageLabel: '开发页面与浏览器交互'};
  if (mode === 'test') return {modeLabel: '自动检查环境', pageLabel: '测试页面'};
  return {modeLabel: '未识别', pageLabel: '未识别'};
}
