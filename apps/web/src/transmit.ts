import { api } from './api'
import { type Context } from './case-api'
import { type Batch, sha, write } from './intake-api'

type Session = { session_id: string; received_parts: number[]; part_size: number }
export async function transmit(
  ctx: Context,
  url: string,
  batch: Batch,
  files: { item_key: string; file: File }[],
  progress: (s: string) => void,
) {
  const { signal, user } = ctx
  for (const { file, item_key } of files) {
    const i = batch.items.find((x) => x.item_key === item_key)
    if (!i || i.state !== 'UPLOADING') continue
    if (
      file.size !== i.size_bytes ||
      file.name !== i.original_name ||
      (await sha(file)) !== i.sha256
    )
      throw Error('所选文件与原清单不符，请重新选择。')
    const path = url + '/items/' + i.id
    const { session_id, part_size, received_parts } = await write<Session>(
      ctx,
      path + '/upload-sessions',
      {},
    )
    const count = Math.ceil(file.size / part_size)
    for (let n = 1; n <= count; n++) {
      if (received_parts.includes(n)) continue
      progress(
        file.name +
          ' · 正在传输第 ' +
          n +
          ' / ' +
          count +
          ' 片，已续接 ' +
          received_parts.length +
          ' 片',
      )
      const blob = file.slice((n - 1) * part_size, n * part_size)
      await api(path + '/upload-sessions/' + session_id + '/parts/' + n, {
        signal,
        token: user.csrf_token,
        part: { blob, sha: await sha(blob) },
        method: 'PUT',
      })
    }
    progress(file.name + ' · 正在核验整件')
    await write(
      ctx,
      path + '/merge',
      { session_id, part_count: count, sha256: i.sha256 },
      i.revision,
    )
  }
}
