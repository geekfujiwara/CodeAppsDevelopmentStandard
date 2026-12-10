import { ManagedIdentityCredential } from '@azure/identity';

export interface SignalRMessage {
  target: string;
  groupName: string;
  arguments: unknown[];
}

export class SignalRTransport {
  private readonly credential: ManagedIdentityCredential;
  private readonly endpoint: URL;
  constructor(endpoint: string, clientId: string) {
    this.endpoint = new URL(endpoint);
    this.credential = new ManagedIdentityCredential({clientId});
  }

  private async request(path: string, init: RequestInit = {}) {
    const {token} = await this.credential.getToken('https://signalr.azure.com/.default');
    const response = await fetch(new URL(path,this.endpoint),{
      ...init,
      headers:{Authorization:`Bearer ${token}`,...init.headers},
    });
    if (!response.ok) {
      throw new Error(`signalr_${response.status}`);
    }
    return response;
  }

  async negotiate(userId: string, control: boolean) {
    const query = new URLSearchParams({ 'api-version':'2024-12-01', userId, minutesToExpire:'30' });
    const response = await this.request(`/api/hubs/quiz/:generateToken?${query}`,{method:'POST'});
    const result = await response.json() as {token?:unknown};
    if (typeof result.token !== 'string' || !result.token) throw new Error('signalr_token_missing');
    await Promise.all([
      this.request(`/api/hubs/quiz/users/${encodeURIComponent(userId)}/groups/quiz-live?api-version=2024-12-01`,{method:'PUT'}),
      ...(control ? [
        this.request(`/api/hubs/quiz/users/${encodeURIComponent(userId)}/groups/quiz-progress?api-version=2024-12-01`,{method:'PUT'}),
      ] : []),
    ]);
    return {url:`${this.endpoint.origin}/client/?hub=quiz`,accessToken:result.token};
  }

  async health() {
    await this.request('/api/health?api-version=2024-12-01',{method:'HEAD'});
  }

  async send(message: SignalRMessage) {
    await this.request(`/api/hubs/quiz/groups/${encodeURIComponent(message.groupName)}/:send?api-version=2024-12-01`,{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({target:message.target,arguments:message.arguments}),
    });
  }
}
