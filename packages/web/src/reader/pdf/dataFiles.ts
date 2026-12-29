/** Fonts, character tables and picture decoders that come with pdf.js. Only some
 *  PDFs need one, so each is downloaded when it is asked for. */
const addresses = import.meta.glob<string>(
  [
    '/node_modules/pdfjs-dist/cmaps/*.bcmap',
    '/node_modules/pdfjs-dist/standard_fonts/*.{pfb,ttf}',
    '/node_modules/pdfjs-dist/wasm/{jbig2,openjpeg,qcms_bg}.wasm',
  ],
  { query: '?url', import: 'default', eager: true },
)

const byName = new Map(
  Object.entries(addresses).map(([path, address]) => [path.split('/').at(-1), address]),
)

export async function readDataFile(name: string): Promise<Uint8Array> {
  const address = byName.get(name)
  if (!address) throw new Error(`pdf.js asked for ${name}, which isn't there`)
  const response = await fetch(address)
  if (!response.ok) throw new Error(`${name}: ${response.status}`)
  return new Uint8Array(await response.arrayBuffer())
}
