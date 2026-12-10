export async function registerLocalShellCache() {
  if (!('serviceWorker' in navigator)) return;
  try {
    const registration = await navigator.serviceWorker.register('/assets/sw.js',{
      scope:'/',updateViaCache:'none',
    });
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller && registration.active) {
      await Promise.race([
        new Promise<void>(resolve => navigator.serviceWorker.addEventListener('controllerchange',() => resolve(),{once:true})),
        new Promise<void>(resolve => setTimeout(resolve,2_000)),
      ]);
    }
  } catch (error) {
    console.warn('service_worker_registration_failed',error instanceof Error ? error.name : 'unknown');
  }
}
