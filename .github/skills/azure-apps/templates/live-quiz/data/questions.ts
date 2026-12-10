import { BLANK, KEYS, LANGS } from '../packages/quiz-core/src/types.js';
import type { Lang, LocalizedQuestion, Question } from '../packages/quiz-core/src/types.js';

type Copy = [
  category: string,
  prompt: string,
  choices: [string, string, string],
  oneLine: string,
  why: string,
  context: string,
];

interface Seed {
  source: string;
  citation: string;
  copies: Record<Lang, Copy>;
  answer: 0 | 1 | 2;
}

const architecture = 'https://learn.microsoft.com/azure/architecture/';

const seeds: Seed[] = [
  {
    source:'Microsoft Learn: Azure Architecture Center',citation:architecture,answer:1,
    copies:{
      ja:['スケーラビリティ','同時参加者を増やすとき、単一サーバーの停止を避ける基本方針は【■■■■■】です。',['すべての処理を1台に集約する','複数のインスタンスへ水平展開する','回線帯域を固定する'],'処理を複数台へ分けます。','水平展開は、1台の負荷と単一障害点を減らしながら需要へ合わせて容量を増やす設計です。','Scale out'],
      en:['Scalability','When more people join, the basic way to avoid depending on one server is to 【■■■■■】.',['put all work on one large server','scale out across multiple instances','freeze the network bandwidth'],'Spread the work across instances.','Scaling out increases capacity while reducing the load and failure risk of any one instance.','Scale out'],
      ko:['확장성','동시 참가자가 늘 때 하나의 서버에 의존하지 않는 기본 방법은 【■■■■■】입니다.',['모든 처리를 한 대에 모은다','여러 인스턴스로 수평 확장한다','네트워크 대역폭을 고정한다'],'여러 인스턴스로 작업을 나눕니다.','수평 확장은 단일 장애 지점을 줄이면서 수요에 맞춰 용량을 늘리는 방식입니다.','Scale out'],
      'zh-Hant':['擴充性','當同時參加者增加時，避免依賴單一伺服器的基本作法是【■■■■■】。',['將所有工作集中在一台伺服器','水平擴充到多個執行個體','固定網路頻寬'],'將工作分散到多個執行個體。','水平擴充可隨需求增加容量，同時降低單一執行個體的負載與故障風險。','Scale out'],
      'zh-Hans':['可扩展性','当并发参与者增加时，避免依赖单台服务器的基本做法是【■■■■■】。',['将所有工作集中在一台服务器','水平扩展到多个实例','固定网络带宽'],'把工作分散到多个实例。','水平扩展可按需求增加容量，同时降低单个实例的负载和故障风险。','Scale out'],
    },
  },
  {
    source:'Microsoft Learn: Managed identities',citation:'https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/overview',answer:2,
    copies:{
      ja:['ID','Azureサービスが共有キーなしで他のサービスへ接続するときは、【■■■■■】を使うのが基本です。',['固定パスワード','接続文字列の公開','Managed Identity'],'管理対象のIDで認証します。','Managed Identityは、長期シークレットをアプリに埋め込まずAzureサービス間の認証を行えます。','Identity'],
      en:['Identity','When an Azure service connects without a shared key, the standard approach is a 【■■■■■】.',['fixed password','published connection string','managed identity'],'Authenticate with a managed identity.','Managed identities let Azure services authenticate without embedding long-lived secrets in the application.','Identity'],
      ko:['ID','Azure 서비스가 공유 키 없이 다른 서비스에 연결할 때 기본 선택은 【■■■■■】입니다.',['고정 암호','공개된 연결 문자열','Managed Identity'],'관리 ID로 인증합니다.','Managed Identity를 사용하면 애플리케이션에 장기 비밀 값을 넣지 않고 Azure 서비스 간에 인증할 수 있습니다.','Identity'],
      'zh-Hant':['身分識別','Azure 服務在不使用共用金鑰的情況下連線其他服務時，標準方式是使用【■■■■■】。',['固定密碼','公開連接字串','Managed Identity'],'使用受管理身分識別驗證。','Managed Identity 可讓 Azure 服務驗證彼此，無須在應用程式中嵌入長期秘密。','Identity'],
      'zh-Hans':['身份认证','Azure 服务在不使用共享密钥时连接其他服务，标准方法是使用【■■■■■】。',['固定密码','公开连接字符串','Managed Identity'],'使用托管标识进行身份验证。','托管标识让 Azure 服务可以相互验证，无须在应用中嵌入长期机密。','Identity'],
    },
  },
  {
    source:'Microsoft Learn: Private endpoints',citation:'https://learn.microsoft.com/azure/private-link/private-endpoint-overview',answer:0,
    copies:{
      ja:['ネットワーク','ストレージをインターネットから直接公開せず、VNet内のプライベートIPで接続するのは【■■■■■】です。',['Private Endpoint','公開URL','共有キー'],'Private Endpointで閉じます。','Private EndpointはデータサービスをVNetのプライベートIPへ結び、公開ネットワークを無効化できるようにします。','Private Link'],
      en:['Network','To reach storage privately over a VNet IP instead of the internet, use a 【■■■■■】.',['private endpoint','public URL','shared key'],'Use a private endpoint.','A private endpoint gives the data service a private IP in the VNet so public network access can be disabled.','Private Link'],
      ko:['네트워크','스토리지를 인터넷에 공개하지 않고 VNet의 사설 IP로 연결하려면 【■■■■■】를 사용합니다.',['Private Endpoint','공개 URL','공유 키'],'Private Endpoint를 사용합니다.','Private Endpoint는 데이터 서비스에 VNet 사설 IP를 제공하여 공용 네트워크를 비활성화할 수 있게 합니다.','Private Link'],
      'zh-Hant':['網路','若要透過 VNet 私人 IP 連線儲存體而不公開到網際網路，應使用【■■■■■】。',['Private Endpoint','公開 URL','共用金鑰'],'使用 Private Endpoint。','Private Endpoint 會為資料服務提供 VNet 私人 IP，因此可停用公開網路存取。','Private Link'],
      'zh-Hans':['网络','若要通过 VNet 私有 IP 连接存储而不公开到互联网，应使用【■■■■■】。',['Private Endpoint','公开 URL','共享密钥'],'使用 Private Endpoint。','Private Endpoint 为数据服务提供 VNet 私有 IP，因此可以禁用公共网络访问。','Private Link'],
    },
  },
  {
    source:'Microsoft Learn: Azure Queue Storage',citation:'https://learn.microsoft.com/azure/storage/queues/storage-queues-introduction',answer:1,
    copies:{
      ja:['非同期処理','短いHTTP応答の後に回答集計を確実に進めるには、受付した出来事を【■■■■■】へ入れます。',['ブラウザーのメモリ','永続Queue','CSSキャッシュ'],'Queueに入れます。','Queueは受付処理と集計処理を分離し、再試行可能な仕事として残します。','Queue'],
      en:['Async work','After a short HTTP response, durable answer aggregation should enqueue the event into a 【■■■■■】.',['browser memory slot','persistent queue','CSS cache'],'Put it in a persistent queue.','A queue separates acknowledgement from aggregation and keeps retryable work after the request completes.','Queue'],
      ko:['비동기 처리','짧은 HTTP 응답 후 답변 집계를 안정적으로 처리하려면 이벤트를 【■■■■■】에 넣습니다.',['브라우저 메모리','영구 Queue','CSS 캐시'],'영구 Queue에 넣습니다.','Queue는 응답과 집계 처리를 분리하고 재시도 가능한 작업으로 보관합니다.','Queue'],
      'zh-Hant':['非同步處理','在簡短的 HTTP 回應後可靠地進行作答彙總，應將事件放入【■■■■■】。',['瀏覽器記憶體','持久 Queue','CSS 快取'],'放入持久 Queue。','Queue 可分離接收與彙總工作，並保留可重試的工作項目。','Queue'],
      'zh-Hans':['异步处理','在短暂的 HTTP 响应之后可靠地执行答题汇总，应将事件放入【■■■■■】。',['浏览器内存','持久 Queue','CSS 缓存'],'放入持久 Queue。','Queue 可分离确认与汇总处理，并将工作保留为可重试任务。','Queue'],
    },
  },
  {
    source:'Microsoft Learn: Cache patterns',citation:'https://learn.microsoft.com/azure/architecture/patterns/cache-aside',answer:2,
    copies:{
      ja:['キャッシュ','問題本文を毎回全員へ配らず再利用するなら、認証済みAPIの秘密データは【■■■■■】。',['HTMLに埋め込む','公開CDNへ保存する','キャッシュ対象から外す'],'認証済みAPIは保存しません。','HTMLや静的素材だけをキャッシュし、本人情報や状態APIをService Workerの対象から外すのが安全です。','API isolation'],
      en:['Caching','When reusing content without sending every question again, private authenticated APIs should be 【■■■■■】.',['embedded in HTML','stored on a public CDN','excluded from the cache'],'Excluded from caching.','Cache only the shell and static assets; keep identity, answers, and state responses outside the service worker cache.','API isolation'],
      ko:['캐시','질문을 매번 다시 보내지 않으려면 인증된 개인 API는 캐시에서 【■■■■■】합니다.',['HTML에 넣기','공개 CDN에 저장','제외'],'캐시에서 제외합니다.','셸과 정적 자산만 캐시하고 본인 정보와 상태 응답은 서비스 워커 캐시에서 제외하는 것이 안전합니다.','API isolation'],
      'zh-Hant':['快取','若要重複使用內容而不重新傳送所有問題，經驗證的私人 API 應【■■■■■】。',['嵌入 HTML','存到公開 CDN','排除於快取之外'],'排除於快取之外。','只快取外殼與靜態資產，身分、答案與狀態回應不可進入 Service Worker 快取。','API isolation'],
      'zh-Hans':['缓存','若要复用内容而不重复发送所有问题，经身份验证的私有 API 应【■■■■■】。',['嵌入 HTML','存储到公共 CDN','排除在缓存之外'],'排除在缓存之外。','只缓存外壳和静态资源，身份、答案与状态响应应排除在 Service Worker 缓存之外。','API isolation'],
    },
  },
  {
    source:'Microsoft Learn: Web Application Firewall',citation:'https://learn.microsoft.com/azure/web-application-firewall/',answer:0,
    copies:{
      ja:['入口保護','Webアプリの前に共通の悪性リクエスト対策を置くなら、【■■■■■】を使います。',['WAF','ブラウザーCookie','CSV'],'WAFを使います。','WAFは、共通のWeb攻撃パターンをアプリの前段で検査・遮断できます。','WAF'],
      en:['Edge protection','To apply shared malicious-request protection in front of a web app, use a 【■■■■■】.',['WAF','browser cookie','CSV file'],'Use a WAF.','A WAF can inspect and block common web attack patterns before they reach the application.','WAF'],
      ko:['진입점 보호','웹 앱 앞에서 악성 요청을 공통으로 차단하려면 【■■■■■】를 사용합니다.',['WAF','브라우저 쿠키','CSV'],'WAF를 사용합니다.','WAF는 공통 웹 공격 패턴을 애플리케이션 앞에서 검사하고 차단할 수 있습니다.','WAF'],
      'zh-Hant':['入口防護','若要在 Web 應用程式前方套用共通的惡意請求防護，應使用【■■■■■】。',['WAF','瀏覽器 Cookie','CSV'],'使用 WAF。','WAF 可在請求抵達應用程式前檢查並封鎖常見的 Web 攻擊模式。','WAF'],
      'zh-Hans':['入口防护','若要在 Web 应用前方实施通用的恶意请求防护，应使用【■■■■■】。',['WAF','浏览器 Cookie','CSV'],'使用 WAF。','WAF 可在请求到达应用前检查并阻止常见的 Web 攻击模式。','WAF'],
    },
  },
  {
    source:'Microsoft Learn: SignalR Service',citation:'https://learn.microsoft.com/azure/azure-signalr/signalr-concept-serverless-development-config',answer:1,
    copies:{
      ja:['リアルタイム','長時間のブラウザー接続をFunctionsのHTTP枠から分離するなら、【■■■■■】を使います。',['15秒ごとの全データ取得','Azure SignalR Service','メール通知'],'SignalRで接続を外出しします。','SignalR Serviceは多数のクライアント接続を維持し、Functionsは変更通知だけを処理できます。','SignalR'],
      en:['Realtime','To keep long browser connections outside the Functions HTTP budget, use 【■■■■■】.',['full polling every 15 seconds','Azure SignalR Service','email notifications'],'Use SignalR for the connection.','SignalR Service maintains many client connections while Functions handles authorization and change messages.','SignalR'],
      ko:['실시간','긴 브라우저 연결을 Functions HTTP 실행량과 분리하려면 【■■■■■】를 사용합니다.',['15초마다 전체 조회','Azure SignalR Service','이메일 알림'],'SignalR 연결을 사용합니다.','SignalR Service는 다수의 클라이언트 연결을 유지하고 Functions는 권한과 변경 알림을 처리합니다.','SignalR'],
      'zh-Hant':['即時通訊','若要將長時間瀏覽器連線與 Functions HTTP 額度分離，應使用【■■■■■】。',['每 15 秒輪詢全部資料','Azure SignalR Service','電子郵件通知'],'使用 SignalR 連線。','SignalR Service 可維持大量用戶端連線，Functions 只處理授權與變更訊息。','SignalR'],
      'zh-Hans':['实时通信','若要将长连接与 Functions HTTP 执行资源分离，应使用【■■■■■】。',['每 15 秒轮询全部数据','Azure SignalR Service','邮件通知'],'使用 SignalR 连接。','SignalR Service 可维持大量客户端连接，Functions 只处理授权与变更消息。','SignalR'],
    },
  },
  {
    source:'Microsoft Learn: Testing',citation:architecture,answer:2,
    copies:{
      ja:['検証','E2E試験でHTTP 200だけを成功条件にしない理由は【■■■■■】ためです。',['URLが長い','HTMLが軽い','画面と状態遷移が正しい必要がある'],'実際の流れを確認します。','HTTP応答が成功しても、ログイン後の画面、回答、表示切替、再接続が壊れている可能性があります。','E2E'],
      en:['Validation','Why should E2E verification require more than HTTP 200? Because 【■■■■■】.',['the URL is long','the HTML is small','the screen and state transitions must work'],'Verify the actual journey.','An endpoint can return 200 while sign-in, answering, reveal transitions, or reconnect behavior is still broken.','E2E'],
      ko:['검증','E2E 검증에서 HTTP 200만 성공으로 보지 않는 이유는 【■■■■■】입니다.',['URL이 길어서','HTML이 작아서','화면과 상태 전환도 작동해야 해서'],'실제 흐름을 확인합니다.','HTTP가 200이어도 로그인, 답변, 정답 공개, 재연결 화면은 동작하지 않을 수 있습니다.','E2E'],
      'zh-Hant':['驗證','E2E 驗證不只看 HTTP 200，是因為【■■■■■】。',['URL 很長','HTML 很小','畫面與狀態轉換也必須正確'],'確認實際流程。','即使端點回傳 200，登入、作答、公開答案或重新連線仍可能失敗。','E2E'],
      'zh-Hans':['验证','E2E 验证不能只看 HTTP 200，因为【■■■■■】。',['URL 很长','HTML 很小','页面与状态切换也必须正确'],'验证真实流程。','即使端点返回 200，登录、答题、公布答案或重新连接仍可能失败。','E2E'],
    },
  },
  {
    source:'Microsoft Learn: Reliability patterns',citation:'https://learn.microsoft.com/azure/architecture/patterns/idempotent-consumer',answer:0,
    copies:{
      ja:['二重実行','同じ回答イベントが再配信されても結果を増やさない処理を【■■■■■】と呼びます。',['べき等処理','公開処理','視覚処理'],'べき等処理です。','同じ入力を何度処理しても状態が1回分になるため、Queueの再配信やネットワーク再試行に耐えられます。','Idempotency'],
      en:['Duplicate delivery','Processing that does not add a result again when the same event is delivered twice is called 【■■■■■】.',['idempotent processing','public processing','visual processing'],'It is idempotent processing.','The same input produces only one committed change, so retries and queue redelivery are safe.','Idempotency'],
      ko:['중복 전달','같은 이벤트가 두 번 전달되어도 결과가 한 번만 적용되는 처리를 【■■■■■】라고 합니다.',['멱등 처리','공개 처리','시각 처리'],'멱등 처리입니다.','같은 입력을 여러 번 처리해도 변경은 한 번만 반영되어 재시도와 큐 재전달에 안전합니다.','Idempotency'],
      'zh-Hant':['重複傳遞','即使相同事件送達兩次也不重複增加結果的處理稱為【■■■■■】。',['冪等處理','公開處理','視覺處理'],'這是冪等處理。','相同輸入只產生一次狀態變更，因此可安全面對重試與佇列重送。','Idempotency'],
      'zh-Hans':['重复投递','即使相同事件送达两次也不会重复增加结果的处理称为【■■■■■】。',['幂等处理','公开处理','视觉处理'],'这是幂等处理。','相同输入只产生一次状态变更，因此可以安全应对重试和队列重复投递。','Idempotency'],
    },
  },
  {
    source:'Microsoft Learn: Retry guidance',citation:'https://learn.microsoft.com/azure/architecture/best-practices/transient-faults',answer:1,
    copies:{
      ja:['再接続','一時的な切断から復帰するとき、短時間に連続再送するより【■■■■■】が安全です。',['常に同じ間隔で送る','ランダムな待機を含むバックオフ','画面を閉じる'],'指数的なバックオフです。','徐々に待ち時間を増やし、少しランダム化すると、復旧中の突発的な再接続を分散できます。','Retry'],
      en:['Recovery','After a transient disconnect, it is safer than sending immediately to use 【■■■■■】.',['the same fixed interval every time','backoff with jitter','closing the browser'],'Use backoff with jitter.','Increasing the delay gradually and adding randomness spreads reconnect attempts after a recovery.','Retry'],
      ko:['재연결','일시적인 연결 끊김에서 복구할 때 즉시 반복 전송보다 【■■■■■】이 안전합니다.',['항상 같은 간격','지터가 있는 백오프','브라우저 종료'],'지터 백오프입니다.','대기 시간을 늘리고 약간 무작위화하면 복구 시점의 재연결을 분산할 수 있습니다.','Retry'],
      'zh-Hant':['重新連線','暫時斷線後恢復時，比立即連續重送更安全的是【■■■■■】。',['每次都用固定間隔','加入隨機抖動的退避重試','關閉瀏覽器'],'使用含抖動的退避重試。','逐漸增加等待時間並加入少量隨機性，可分散復原期間的重連請求。','Retry'],
      'zh-Hans':['重新连接','短暂断线后恢复时，比立即连续重发更安全的是【■■■■■】。',['每次都用固定间隔','带随机抖动的退避重试','关闭浏览器'],'使用带抖动的退避重试。','逐步增加等待时间并加入少量随机性，可以分散恢复期间的重连请求。','Retry'],
    },
  },
];

function localized(seed: Seed, lang: Lang, index: number): LocalizedQuestion {
  const [category,prompt,choices,oneLine,why,context] = seed.copies[lang];
  const answer = choices[seed.answer];
  return {
    category,
    prompt,
    choices:choices.map((text,choice) => ({key:KEYS[choice],text})),
    explanation:{oneLine,why,filled:answer},
    source:seed.source,
    citations:[{label:seed.source,url:seed.citation}],
    diagram:{
      type:'row',
      title:category,
      nodes:[
        {label:index === 0 ? 'Participants' : 'Input',tone:'blue',icon:'group'},
        {label:context,tone:'indigo',icon:'spark',hidden:true},
        {label:index === seeds.length - 1 ? 'Recovery' : 'Service',tone:'teal',icon:'cloud'},
      ],
    },
    related:[],
    scoreMultiplier:index === seeds.length - 1 ? 10 : 1,
  };
}

export const seedQuestions: Question[] = seeds.map((seed,index) => {
  const japanese = localized(seed,'ja',index);
  return {
    ...japanese,no:index+1,answer:KEYS[seed.answer],
    i18n:Object.fromEntries(LANGS.filter(lang => lang !== 'ja')
      .map(lang => [lang,localized(seed,lang,index)])) as Question['i18n'],
  };
});

export const withLearningMaterials = (question: Question) => question;

for (const question of seedQuestions) {
  if (question.prompt.split(BLANK).length !== 2) throw new Error('A template question must contain exactly one blank.');
}
