import * as THREE from "three"
import { GLTFLoader, type GLTFParser } from "three/addons/loaders/GLTFLoader.js"
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js"

const GL_FILTERS: Record<number, THREE.MagnificationTextureFilter | THREE.MinificationTextureFilter> = {
  9728: THREE.NearestFilter,
  9729: THREE.LinearFilter,
  9984: THREE.NearestMipmapNearestFilter,
  9985: THREE.LinearMipmapNearestFilter,
  9986: THREE.NearestMipmapLinearFilter,
  9987: THREE.LinearMipmapLinearFilter,
}
const GL_WRAP: Record<number, THREE.Wrapping> = {
  33071: THREE.ClampToEdgeWrapping,
  33648: THREE.MirroredRepeatWrapping,
  10497: THREE.RepeatWrapping,
}

type GltfJson = {
  textures?: { source?: number; sampler?: number; name?: string }[]
  images?: { bufferView?: number; mimeType?: string; uri?: string; name?: string }[]
  samplers?: { magFilter?: number; minFilter?: number; wrapS?: number; wrapT?: number }[]
}

class CspSafeTexturePlugin {
  readonly name = "CSP_SAFE_EMBEDDED_TEXTURES"
  private cache = new Map<number, Promise<THREE.Texture>>()
  private parser: GLTFParser

  constructor(parser: GLTFParser) {
    this.parser = parser
  }

  loadTexture(textureIndex: number): Promise<THREE.Texture> | null {
    const json = this.parser.json as GltfJson
    const definition = json.textures?.[textureIndex]
    const image = definition?.source === undefined ? undefined : json.images?.[definition.source]
    const inline = image?.uri?.startsWith("data:") ? image.uri : null
    if (!definition || !image || (image.bufferView === undefined && !inline)) return null

    const hit = this.cache.get(textureIndex)
    if (hit) return hit

    const bytes: Promise<ArrayBuffer> = inline
      ? Promise.resolve(decodeDataUrl(inline))
      : this.parser.getDependency("bufferView", image.bufferView!)
    const mime = image.mimeType ?? (inline ? inline.slice(5, inline.indexOf(";")) : "image/jpeg")
    const texture = bytes
      .then((buffer) => createImageBitmap(new Blob([buffer], { type: mime }), {
        premultiplyAlpha: "none",
        colorSpaceConversion: "none",
      }))
      .then((bitmap) => {
        const result = new THREE.Texture(bitmap)
        result.flipY = false
        result.name = definition.name ?? image.name ?? ""
        const sampler = (definition.sampler === undefined ? undefined : json.samplers?.[definition.sampler]) ?? {}
        result.magFilter = (GL_FILTERS[sampler.magFilter ?? 0] as THREE.MagnificationTextureFilter) ?? THREE.LinearFilter
        result.minFilter = GL_FILTERS[sampler.minFilter ?? 0] ?? THREE.LinearMipmapLinearFilter
        result.wrapS = GL_WRAP[sampler.wrapS ?? 0] ?? THREE.RepeatWrapping
        result.wrapT = GL_WRAP[sampler.wrapT ?? 0] ?? THREE.RepeatWrapping
        result.needsUpdate = true
        this.parser.associations.set(result, { textures: textureIndex })
        return result
      })
      .catch(() => null as unknown as THREE.Texture)
    this.cache.set(textureIndex, texture)
    return texture
  }
}

export function createCspSafeGltfLoader(manager = new THREE.LoadingManager()): GLTFLoader {
  manager.setURLModifier((url) => {
    if (url.startsWith("data:")) return url
    throw new Error("外部ファイル参照は読み込めません。形状・テクスチャを内包した GLB が必要です。")
  })
  const loader = new GLTFLoader(manager)
  loader.setMeshoptDecoder(MeshoptDecoder)
  loader.register((parser) => new CspSafeTexturePlugin(parser))
  return loader
}

export function decodeDataUrl(url: string): ArrayBuffer {
  const binary = atob(url.slice(url.indexOf(",") + 1))
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  return bytes.buffer
}
