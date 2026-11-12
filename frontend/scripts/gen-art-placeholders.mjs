import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src/assets/ui')
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'))
if (manifest.watermark !== 'sample' || manifest.slots.length !== 12) throw new Error('Invalid placeholder manifest')
for (const slot of manifest.slots) {
  const { slotId, placeholderFile, placeholderWidth: width = slot.width, placeholderHeight: height = slot.height } = slot
  if (!/^[a-z0-9-]+$/.test(slotId) || !/^ui-[a-z0-9-]+\.svg$/.test(placeholderFile)
    || !Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) throw new Error('Invalid slot: ' + slotId)
  const textSize = Math.max(12, Math.round(Math.min(width, height) / 24))
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
  <defs>
    <pattern id="sample" width="200" height="100" patternUnits="userSpaceOnUse" patternTransform="rotate(-30)">
      <text x="12" y="60" font-family="sans-serif" font-size="28" fill="#888888" fill-opacity="0.55">sample</text>
    </pattern>
  </defs>
  <rect width="${width}" height="${height}" fill="#cccccc"/>
  <rect width="${width}" height="${height}" fill="url(#sample)"/>
  <rect x="0" y="${height / 2 - textSize * 2}" width="${width}" height="${textSize * 4}" fill="#cccccc" fill-opacity="0.9"/>
  <g font-family="sans-serif" font-size="${textSize}" fill="#444444" text-anchor="middle">
    <text x="${width / 2}" y="${height / 2 - textSize / 2}">${slotId}</text>
    <text x="${width / 2}" y="${height / 2 + textSize}">${width} × ${height}</text>
  </g>
</svg>
`
  const output = path.join(root, placeholderFile)
  if (!fs.existsSync(output) || fs.readFileSync(output, 'utf8') !== svg) fs.writeFileSync(output, svg, 'utf8')
}
console.log('Generated 12 deterministic sample placeholders from manifest.json')