import { useEffect, useRef, useState } from "react"
import { Box, CircleAlert, MousePointer2, Rotate3D } from "lucide-react"
import * as THREE from "three"
import { OrbitControls } from "three/addons/controls/OrbitControls.js"
import previewUrl from "@/assets/models/refinery-unit-v2-preview.webp"
import modelDataUrl from "@/assets/models/refinery-unit-v2-csp.glb?inline"
import { createCspSafeGltfLoader, decodeDataUrl } from "@/lib/csp-safe-gltf"
import { createRenderScheduler } from "@/lib/render-scheduler"
import { LoadingStatus } from "@/components/page-loading"

type ViewerStatus = "loading" | "ready" | "error"

export default function PlantModelViewer() {
  const hostRef = useRef<HTMLDivElement>(null)
  const [status, setStatus] = useState<ViewerStatus>("loading")
  const [error, setError] = useState("")

  useEffect(() => {
    const host = hostRef.current
    if (!host) return

    let renderer: THREE.WebGLRenderer | undefined
    let disposed = false
    let resizeObserver: ResizeObserver | undefined
    let controls: OrbitControls | undefined
    let scene: THREE.Scene | undefined
    let renderScheduler: ReturnType<typeof createRenderScheduler> | undefined

    const disposeObject = (object: THREE.Object3D) => {
      const geometries = new Set<THREE.BufferGeometry>()
      const materials = new Set<THREE.Material>()
      const textures = new Set<THREE.Texture>()
      object.traverse((child) => {
        if (!(child instanceof THREE.Mesh || child instanceof THREE.LineSegments)) return
        geometries.add(child.geometry)
        for (const material of Array.isArray(child.material) ? child.material : [child.material]) {
          materials.add(material)
          for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value)
        }
      })
      geometries.forEach((geometry) => geometry.dispose())
      materials.forEach((material) => material.dispose())
      textures.forEach((texture) => texture.dispose())
    }

    void (async () => {
      try {
        renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
        renderer.outputColorSpace = THREE.SRGBColorSpace
        renderer.toneMapping = THREE.ACESFilmicToneMapping
        renderer.toneMappingExposure = 1.1
        renderer.shadowMap.enabled = true
        renderer.shadowMap.type = THREE.PCFShadowMap
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75))
        renderer.setClearColor(0x15132d, 1)

        const canvas = renderer.domElement
        canvas.setAttribute("role", "img")
        canvas.setAttribute("aria-label", "CC0精油プラントの3Dモデル。ドラッグで回転、ホイールで拡大できます。")
        canvas.style.display = "block"
        host.appendChild(canvas)

        const activeScene = new THREE.Scene()
        scene = activeScene
        activeScene.fog = new THREE.Fog(0x071525, 90, 240)
        const camera = new THREE.PerspectiveCamera(42, 1, 0.05, 1000)
        controls = new OrbitControls(camera, canvas)
        controls.enableDamping = true
        controls.dampingFactor = 0.08
        controls.maxPolarAngle = Math.PI / 2 - 0.02
        renderScheduler = createRenderScheduler(() => {
          if (disposed || !renderer || !scene) return
          controls?.update()
          renderer.render(scene, camera)
        })
        controls.addEventListener("change", renderScheduler.schedule)

        activeScene.add(new THREE.HemisphereLight(0xcffafe, 0x475569, 2.7))
        const sun = new THREE.DirectionalLight(0xfff7d6, 4.2)
        sun.position.set(-45, 80, 55)
        sun.castShadow = true
        sun.shadow.mapSize.set(1024, 1024)
        activeScene.add(sun)

        const parsed = await createCspSafeGltfLoader().parseAsync(decodeDataUrl(modelDataUrl), "")
        if (disposed) {
          disposeObject(parsed.scene)
          return
        }
        parsed.scene.traverse((child) => {
          if (!(child instanceof THREE.Mesh)) return
          child.castShadow = true
          child.receiveShadow = true
        })
        activeScene.add(parsed.scene)

        const bounds = new THREE.Box3().setFromObject(parsed.scene)
        const center = bounds.getCenter(new THREE.Vector3())
        const size = bounds.getSize(new THREE.Vector3())
        const radius = Math.max(bounds.getBoundingSphere(new THREE.Sphere()).radius, 1)
        camera.far = Math.max(1000, radius * 12)
        controls.minDistance = radius * 0.18
        controls.maxDistance = radius * 5
        const direction = new THREE.Vector3(1.45, 0.95, 1.65).normalize()
        camera.position.copy(center).addScaledVector(direction, radius * 4)
        controls.target.copy(center)
        controls.update()

        const ground = new THREE.Mesh(
          new THREE.PlaneGeometry(Math.max(size.x * 1.8, 90), Math.max(size.z * 1.8, 70)),
          new THREE.MeshStandardMaterial({ color: 0x142a3c, roughness: 0.95, metalness: 0.05 }),
        )
        ground.rotation.x = -Math.PI / 2
        ground.position.y = bounds.min.y - 0.05
        ground.receiveShadow = true
        activeScene.add(ground)

        const grid = new THREE.GridHelper(Math.max(size.x, size.z) * 1.8, 20, 0x38bdf8, 0x31566e)
        grid.position.y = bounds.min.y - 0.01
        activeScene.add(grid)

        const resize = () => {
          if (!renderer) return
          const width = Math.max(host.clientWidth, 1)
          const height = Math.max(host.clientHeight, 1)
          camera.aspect = width / height
          camera.updateProjectionMatrix()
          renderer.setSize(width, height, false)
          renderScheduler?.schedule()
        }
        resizeObserver = new ResizeObserver(resize)
        resizeObserver.observe(host)
        resize()

        renderScheduler.schedule()
        setStatus("ready")
      } catch (cause) {
        if (!disposed) {
          setError(cause instanceof Error ? cause.message : "3Dモデルの初期化に失敗しました。")
          setStatus("error")
        }
      }
    })()

    return () => {
      disposed = true
      renderScheduler?.dispose()
      resizeObserver?.disconnect()
      controls?.dispose()
      if (scene) disposeObject(scene)
      renderer?.dispose()
      renderer?.domElement.remove()
    }
  }, [])

  return (
    <div data-plant-viewer className="cockpit-feature overflow-hidden rounded-2xl border">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
        <div>
          <p className="flex items-center gap-2 text-sm font-semibold"><Box className="h-4 w-4 text-primary" />外部サンプル設備モデル</p>
          <p className="mt-1 text-xs text-muted-foreground">架空の精油プラント / CC0-1.0 / 44 × 53.8 × 30 m / CSP軽量版</p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <span className="flex items-center gap-1.5"><Rotate3D className="h-3.5 w-3.5" />ドラッグで回転</span>
          <span className="flex items-center gap-1.5"><MousePointer2 className="h-3.5 w-3.5" />ホイールで拡大</span>
        </div>
      </div>
      <div ref={hostRef} className="relative h-[420px] min-h-80 w-full sm:h-[500px]">
        {status === "loading" && (
          <div className="absolute inset-0 z-10 grid place-items-center bg-sidebar p-4">
            <img src={previewUrl} alt="" className="absolute inset-0 h-full w-full object-cover opacity-20" />
            <LoadingStatus className="relative rounded-xl border bg-card p-4" label="設備モデルを読み込んでいます" />
          </div>
        )}
        {status === "error" && (
          <div role="alert" className="absolute inset-0 z-10 grid place-items-center bg-sidebar p-8 text-center">
            <div>
              <CircleAlert className="mx-auto h-8 w-8 text-warning" />
              <p className="mt-3 font-semibold">3D表示を開始できませんでした</p>
              <p className="mt-2 max-w-lg text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{error}</p>
            </div>
          </div>
        )}
      </div>
      <p className="border-t px-4 py-3 text-xs leading-5 text-muted-foreground">
        Tevy の CC0 1.0 3D asset を同梱。実設備の寸法検証・設計・構造安全判断には使用しません。
      </p>
    </div>
  )
}
