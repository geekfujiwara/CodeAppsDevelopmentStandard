import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Check, GitMerge, Search, X } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { LoadingSkeletonList } from "@/components/loading-skeleton"
import { formatDateTime } from "@/lib/date-format"
import { EVAL_CONVERSATIONS_KEY, listEvalConversations, reviewConversation, type EvalConversation } from "@/lib/eval-conversations"

const statusLabel = (value: number | null) => ({1:"AI提案",2:"承認済み",3:"却下",4:"手動"} as Record<number,string>)[value ?? 0] ?? "未確認"
function Detail({ item }: { item: EvalConversation }) {
  const client = useQueryClient()
  const mutation = useMutation({ mutationFn: (accepted: boolean) => reviewConversation(item.id, accepted), onSuccess: () => client.invalidateQueries({ queryKey: EVAL_CONVERSATIONS_KEY }) })
  return <Card className="min-w-0"><CardHeader><div className="flex flex-wrap items-center gap-2"><CardTitle className="text-base">{item.title || item.name}</CardTitle><Badge variant="outline">{statusLabel(item.stitchStatus)}</Badge><Badge variant="secondary">{item.outcome || "未判定"}</Badge>{item.stitchConfidence !== null && <Badge variant="secondary">{Math.round(item.stitchConfidence * 100)}%</Badge>}</div></CardHeader><CardContent className="space-y-4 text-sm">
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><div><div className="text-xs text-muted-foreground">相手</div><div>{item.actor || "不明"}</div></div><div><div className="text-xs text-muted-foreground">経路</div><div>{item.source || "不明"}</div></div><div><div className="text-xs text-muted-foreground">ターン数</div><div>{item.turnCount ?? item.turnNames.length}</div></div><div><div className="text-xs text-muted-foreground">相関方法</div><div>{item.stitchMethod || "不明"}</div></div></div>
    <div><div className="text-xs text-muted-foreground">利用目的</div><p className="mt-1 rounded-md border bg-muted/20 p-3">{item.intent || "（未分析）"}</p></div>
    <div><div className="text-xs text-muted-foreground">会話要約</div><p className="mt-1 whitespace-pre-wrap rounded-md border p-3">{item.summary || "（未分析）"}</p></div>
    <div><div className="text-xs text-muted-foreground">相関の根拠</div><p className="mt-1 text-muted-foreground">{item.stitchReason || "（未記録）"}</p></div>
    <div><div className="text-xs text-muted-foreground">対象Turn</div><div className="mt-2 flex flex-wrap gap-2">{item.turnNames.map((name) => <code key={name} className="rounded bg-muted px-2 py-1 text-xs">{name}</code>)}</div></div>
    <div className="flex flex-wrap items-center gap-2"><span className="text-xs text-muted-foreground">{formatDateTime(item.startedOn)} 〜 {formatDateTime(item.completedOn)}</span><div className="ml-auto flex gap-2"><Button size="sm" variant="outline" disabled={mutation.isPending} onClick={() => mutation.mutate(false)}><X className="mr-1.5 size-3.5" />分離する</Button><Button size="sm" disabled={mutation.isPending} onClick={() => mutation.mutate(true)}><Check className="mr-1.5 size-3.5" />相関を承認</Button></div></div>
  </CardContent></Card>
}
export default function Conversations() {
  const [search,setSearch]=useState("")
  const {data,isLoading,isError,error}=useQuery({queryKey:EVAL_CONVERSATIONS_KEY,queryFn:listEvalConversations})
  const items=useMemo(()=>{const term=search.trim().toLowerCase();return(data??[]).filter((item)=>!term||[item.title,item.actor,item.intent,item.summary,item.conversationId].some((value)=>value.toLowerCase().includes(term)))},[data,search])
  const [selectedId,setSelectedId]=useState("")
  const selected=items.find((item)=>item.id===selectedId)??items[0]
  if(isLoading)return<LoadingSkeletonList count={4}/>
  if(isError)return<p className="text-sm text-destructive">会話を取得できませんでした: {(error as Error).message}</p>
  return <div className="space-y-4"><div><h1 className="text-2xl font-bold tracking-tight">会話フロー</h1><p className="text-muted-foreground">別sessionも含めて意味的に結び付けた一連の会話</p></div><div className="relative max-w-md"><Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" /><Input className="pl-9" placeholder="相手・目的・要約を検索" value={search} onChange={(event)=>setSearch(event.target.value)} /></div>{items.length===0?<p className="text-sm text-muted-foreground">まだ評価された会話がありません。</p>:<div className="grid min-w-0 gap-4 lg:grid-cols-[300px_minmax(0,1fr)]"><ul className="min-w-0 space-y-2">{items.map((item)=><li key={item.id}><button type="button" onClick={()=>setSelectedId(item.id)} className={`w-full rounded-lg border p-3 text-left ${selected?.id===item.id?"border-primary bg-primary/5":"hover:bg-muted"}`}><div className="flex items-center gap-2"><GitMerge className="size-3.5 text-primary" /><span className="truncate text-sm font-medium">{item.title||item.name}</span></div><div className="mt-1 flex flex-wrap gap-1"><Badge variant="outline">{item.turnCount??0} Turn</Badge><Badge variant="secondary">{statusLabel(item.stitchStatus)}</Badge></div><p className="mt-2 line-clamp-2 text-xs text-muted-foreground">{item.summary}</p></button></li>)}</ul>{selected&&<Detail item={selected}/>}</div>}</div>
}
