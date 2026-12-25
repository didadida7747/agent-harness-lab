/** 高 DPI 画布尺寸同步（同时校验宽高并取整，消除小数 DPR 抖动）。 */
export function syncCanvasSize(canvas, stateObj, onResize) {
  if (!canvas || !canvas.clientWidth || !canvas.clientHeight) return false;
  const dpr = window.devicePixelRatio || 1;
  const targetW = Math.round(canvas.clientWidth * dpr);
  const targetH = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== targetW || canvas.height !== targetH || stateObj.dpr !== dpr) {
    stateObj.dpr = dpr;
    canvas.width = targetW;
    canvas.height = targetH;
    onResize?.();
    return true;
  }
  return false;
}

/** 绑定 ResizeObserver，并在重绑或销毁时自动清理旧观察器。 */
export function attachCanvasResizeObserver(canvas, stateObj, onResize) {
  if (stateObj.ro) {
    stateObj.ro.disconnect();
    stateObj.ro = null;
  }
  if (typeof ResizeObserver === "undefined" || !canvas) return;
  const ro = new ResizeObserver(() => {
    syncCanvasSize(canvas, stateObj, onResize);
  });
  ro.observe(canvas);
  stateObj.ro = ro;
}

export function detachCanvasResizeObserver(stateObj) {
  if (stateObj.ro) {
    stateObj.ro.disconnect();
    stateObj.ro = null;
  }
}

export function drawGridBackground(ctx, width, height, strokeStyle = "rgba(35,45,85,.35)", step = 44) {
  ctx.strokeStyle = strokeStyle;
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 0; x < width; x += step) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
  }
  for (let y = 0; y < height; y += step) {
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
  }
  ctx.stroke();
}
