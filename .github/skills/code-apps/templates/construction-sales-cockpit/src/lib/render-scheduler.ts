interface SchedulerHost {
  request: (callback: FrameRequestCallback) => number
  cancel: (handle: number) => void
}

const browserHost = (): SchedulerHost => ({
  request: (callback) => window.requestAnimationFrame(callback),
  cancel: (handle) => window.cancelAnimationFrame(handle),
})

export function createRenderScheduler(render: () => void, host: SchedulerHost = browserHost()) {
  let frame: number | undefined
  let disposed = false
  const schedule = () => {
    if (disposed || frame !== undefined) return
    frame = host.request(() => {
      frame = undefined
      if (!disposed) render()
    })
  }
  const dispose = () => {
    if (disposed) return
    disposed = true
    if (frame !== undefined) host.cancel(frame)
    frame = undefined
  }
  return { schedule, dispose }
}
