/* 主题与主色尽早应用，避免闪烁；外置成文件是因为 CSP script-src 未开放内联脚本（见 index.html 头注释） */
document.documentElement.dataset.theme = localStorage.getItem('theme') || 'light';
(() => {
    const p = localStorage.getItem('primary');
    if (p && p !== 'peach') document.documentElement.dataset.primary = p;
})();
/* §3.4 字号档（标准/大）：只放大文字（--fs-scale），不动骨架与控件高度 */
(() => {
    const s = localStorage.getItem('font-size');
    if (s === 'large') document.documentElement.dataset.fontSize = 'large';
})();
/* 外观开关：材质（不透明底）/ 减弱动效，尽早应用避免闪一下半透明 */
(() => {
    if (localStorage.getItem('material') === 'off') document.documentElement.dataset.matOff = '';
    if (localStorage.getItem('reduce-motion') === '1') document.documentElement.dataset.reduceMotion = '';
})();
/* 形态开关（2026-12-09 竖屏适配）：安卓壳注入 window.__AIGIRL_FORM__='phone'；
   浏览器预览用 ?form=phone 手动开。桌面 Electron 两者皆无 → 属性不写 → 零影响。 */
(() => {
    const q = new URLSearchParams(location.search).get('form');
    const f = (typeof window.__AIGIRL_FORM__ === 'string' && window.__AIGIRL_FORM__) || q;
    if (f === 'phone') document.documentElement.dataset.form = 'phone';
    // 共享判定（chat.js / settings.js 只读，禁止在各自脚本再 const 声明同名，避免全局词法环境重声明报错）
    window.__isPhone = document.documentElement.dataset.form === 'phone';
})();
