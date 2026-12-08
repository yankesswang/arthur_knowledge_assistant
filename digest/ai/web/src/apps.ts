// 獨立版只需要 portal apps.ts 裡的 alphaNoteUrl：影片筆記連到 alpha_note 前端。
// 遠端瀏覽時用 VITE_ALPHA_NOTE_URL（公開網址），本機用 127.0.0.1:7654。
const LOCAL_ALPHA_NOTE = 'http://127.0.0.1:7654'

export function alphaNoteUrl(key: string): string {
  const isRemote = !window.location.hostname.includes('localhost') &&
                   !window.location.hostname.includes('127.0.0.1')
  const publicUrl = (import.meta.env.VITE_ALPHA_NOTE_URL as string | undefined) || LOCAL_ALPHA_NOTE
  const base = (isRemote ? publicUrl : LOCAL_ALPHA_NOTE).replace(/\/$/, '')
  return `${base}/?note=${encodeURIComponent(key)}`
}
