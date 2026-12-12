export const posCacheFamilies = ['pos', 'inventory', 'catalog', 'dashboard', 'forecasts', 'reorder', 'data-quality']
export function invalidatePosViews(client, sessionVersion, storeId) {
  for (const family of posCacheFamilies) client.invalidateQueries({ queryKey: [family, sessionVersion, storeId] })
}
export function announcePosStockChange(storeId) {
  if (typeof BroadcastChannel !== 'function') return
  const channel = new BroadcastChannel('smartstock-pos-stock')
  channel.postMessage({ type: 'stock-changed', storeId })
  channel.close()
}
