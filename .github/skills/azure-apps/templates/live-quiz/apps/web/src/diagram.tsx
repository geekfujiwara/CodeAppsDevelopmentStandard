import { useId, useLayoutEffect, useRef, useState } from 'react';
import type { Diagram, DiagramIcon, Node } from '../../../packages/quiz-core/src/types.js';
import type { T } from './i18n.js';

const icons: Record<DiagramIcon,string> = {
  person:'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2',
  spark:'m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z',
  shield:'M12 3 4 6v5c0 5 4 8.5 8 10 4-1.5 8-5 8-10V6l-8-3Zm-3.5 9 2.5 2.5 4.5-5',
  book:'M4 5h6a2 2 0 0 1 2 2v13a3 3 0 0 0-3-3H4Zm16 0h-6a2 2 0 0 0-2 2v13a3 3 0 0 1 3-3h5Z',
  group:'M14 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0Zm-9 12v-2a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2m1-15a3 3 0 0 1 0 6m2 3a4 4 0 0 1 2 4v2',
  target:'M22 12a10 10 0 1 1-10-10 10 10 0 0 1 10 10Zm-5 0a5 5 0 1 1-5-5 5 5 0 0 1 5 5Zm-5 0h.01',
  clock:'M22 12a10 10 0 1 1-10-10 10 10 0 0 1 10 10ZM12 6v6l4 2',
  message:'M4 4h16v13H9l-5 4V4Zm4 5h8m-8 4h5',
  briefcase:'M3 7h18v13H3Zm5 0V4h8v3m-13 6h18m-11 0v2h4v-2',
  search:'M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-1.8 4.2L21 21',
  layers:'m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5m-18 4 9 5 9-5',
  globe:'M22 12a10 10 0 1 1-10-10 10 10 0 0 1 10 10ZM2 12h20m-10-10c5 5 5 15 0 20-5-5-5-15 0-20Z',
  plug:'M9 10V4m6 6V4M7 10h10v3a5 5 0 0 1-5 5v3m-5-11v3a5 5 0 0 0 5 5',
  tools:'m14 7 3 3 4-4a6 6 0 0 1-7 8.5L7 21l-4-4 6.5-7A6 6 0 0 1 18 3Z',
  bell:'M5 17h14l-2-3V9a5 5 0 0 0-10 0v5Zm5 3a2 2 0 0 0 4 0',
  filter:'M3 5h18l-7 8v5l-4 2v-7Z',
  check:'m4 12 5 5L20 6',
  dismiss:'M4 5h16v14H4Zm4 7h8',
  chip:'M7 7h10v10H7ZM9 10h6v4H9Zm0-7v4m6-4v4M9 17v4m6-4v4M3 9h4m-4 6h4m10-6h4m-4 6h4',
  cloud:'M6 18a4 4 0 1 1 .5-8A6 6 0 0 1 18 9.5a4.25 4.25 0 1 1 .75 8.5Z',
  database:'M20 6c0 2-3.5 3.5-8 3.5S4 8 4 6s3.5-3.5 8-3.5S20 4 20 6Zm-16 0v12c0 2 3.5 3.5 8 3.5s8-1.5 8-3.5V6M4 12c0 2 3.5 3.5 8 3.5s8-1.5 8-3.5',
  code:'m8 6-6 6 6 6m8-12 6 6-6 6m-2-14-4 16',
  app:'M3 5h18v14H3Zm0 4h18m-15-2h.01m3 0h.01m0 5h3v3H9Zm5 0h3v3h-3Z',
  branch:'M5 4v7a4 4 0 0 0 4 4h10m-4-4 4 4-4 4M5 8h14m-4-4 4 4-4 4',
  image:'M3 4h18v16H3Zm0 12 5-5 4 4 3-3 6 5m-5-9h.01',
  tag:'M4 4h8l8 8-8 8-8-8Zm4 4h.01',
  play:'M4 4h16v16H4Zm6 4 6 4-6 4Z',
};

type Item = { key: string; node: Node };
type Card = Item & { x: number; y: number; w: number; h: number };
type Link = { path: string; arrow?: true; kind?: 'foundation' | 'return' };
type Heights = Record<string,number>;
const PAD = 8;
const masked = (node: Node) => Boolean(node.hidden && !node.label);
const top = (card: Card) => [card.x + card.w / 2,card.y] as const;
const bottom = (card: Card) => [card.x + card.w / 2,card.y + card.h] as const;
const sameRow = (a: Card, b: Card) => a.y === b.y;

function arrange(diagram: Diagram, width: number, heights: Heights) {
  const cards: Card[] = [];
  const links: Link[] = [];
  const compact = diagram.type === 'row';
  const inset = compact ? 4 : 9;
  const inner = width - PAD * 2;
  const entries = diagram.nodes.map((node,index) => ({ node,key:`node-${index}` }));
  let y = PAD;

  const row = (items: Item[], gap: number, span = inner) => {
    const w = (span - (items.length - 1) * gap) / items.length;
    const h = Math.max(compact ? 59 : 52,...items.map(item => (heights[item.key] ?? 54) + inset * 2));
    const rowCards = items.map((item,index) => ({...item,x:(width-span)/2 + index * (w+gap),y,w,h}));
    cards.push(...rowCards);
    y += h;
    return rowCards;
  };
  const down = (from: Card,to: Card,arrow?: true) => {
    const [x1,y1] = bottom(from);
    const [x2,y2] = top(to);
    const joint = (y1+y2)/2;
    links.push({path:`M${x1} ${y1} V${joint} H${x2} V${y2 - 2}`,arrow});
  };
  const forward = (from: Card,to: Card) => {
    if (!sameRow(from,to)) { down(from,to,true); return; }
    const cy = from.y + from.h / 2;
    links.push({path:`M${from.x+from.w} ${cy} H${to.x-2}`,arrow:true});
  };

  let center: Card | undefined;
  if (diagram.center) {
    [center] = row([{key:'center',node:diagram.center}],0,inner * .75);
    y += 24;
  }
  if (diagram.type === 'fork' && entries.length >= 3) {
    const [input,decision] = row(entries.slice(0,2),18);
    forward(input,decision);
    y += 26;
    const outcomes = row(entries.slice(2),9);
    for (const outcome of outcomes) down(decision,outcome,true);
    if (center) down(center,input);
  } else if (diagram.type === 'stack' || diagram.type === 'bars') {
    let above = center;
    for (const [index,entry] of entries.entries()) {
      const span = diagram.type === 'bars' ? inner : inner * (.70 + .30 * index / Math.max(1,entries.length-1));
      const [layer] = row([entry],0,span);
      if (above) down(above,layer);
      above = layer;
      if (index < entries.length-1) y += 10;
    }
  } else {
    const perRow = compact ? entries.length : Math.min(entries.length,width < 400 && entries.length > 3 ? 2 : 3);
    const roles = diagram.type === 'roles';
    const pillars = diagram.type === 'pillars';
    const cycle = diagram.type === 'cycle';
    const flow = diagram.type === 'flow' || cycle;
    let previous: Card | undefined;
    for (let at=0; at<entries.length; at+=perRow) {
      const group = entries.slice(at,at+perRow);
      const displayWidth = inner * (group.length === 1 && entries.length === 1 ? .75 : 1);
      const line = row(group,compact ? 5 : flow ? 18 : 10,displayWidth);
      for (const card of line) {
        if (previous && flow) forward(previous,card);
        else if (center && !cycle) down(center,card);
        previous = card;
      }
      if (center && cycle && at === 0) down(center,line[0]);
      if (pillars || roles || compact) {
        const base = y + (pillars ? 7 : 6);
        links.push({path:`M${line[0].x} ${base} H${line.at(-1)!.x+line.at(-1)!.w}`,kind:'foundation'});
        for (const card of line) {
          const [cx,cy] = bottom(card);
          links.push({path:`M${cx} ${cy} V${base}`,kind:'foundation'});
        }
        y = base;
      }
      if (cycle && line.length > 1) {
        const [left,cy] = bottom(line[0]);
        const [right] = bottom(line.at(-1)!);
        links.push({path:`M${right} ${cy+2} V${cy+12} H${left} V${cy+2}`,arrow:true,kind:'return'});
        y = cy + 14;
      }
      if (at+perRow < entries.length) y += 22;
    }
  }
  if (diagram.footer) {
    y += 15;
    row([{key:'footer',node:diagram.footer}],0,inner);
  }
  return {cards,links,height:y+PAD,inset};
}

export function DiagramView({diagram,t}: {diagram: Diagram; t: T}) {
  const id = useId();
  const figure = useRef<HTMLElement>(null);
  const [metrics,setMetrics] = useState<{width: number; heights: Heights}>({width:420,heights:{}});
  const {width,heights} = metrics;
  const {cards,links,height,inset} = arrange(diagram,width,heights);
  useLayoutEffect(() => {
    const element = figure.current;
    if (!element) return;
    const labels = [...element.querySelectorAll<HTMLElement>('[data-diagram-key]')];
    // Measure the browser's real line breaks, including CJK and long unspaced phrases.
    const measure = () => {
      const nextWidth = Math.floor(element.clientWidth);
      if (nextWidth < 100) return;
      const nextHeights = Object.fromEntries(labels.map(label => [label.dataset.diagramKey!,label.offsetHeight]));
      setMetrics(previous => previous.width === nextWidth && Object.keys(previous.heights).length === labels.length &&
        Object.entries(nextHeights).every(([key,value]) => previous.heights[key] === value) ?
        previous : {width:nextWidth,heights:nextHeights});
    };
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    for (const label of labels) observer.observe(label);
    measure();
    return () => observer.disconnect();
  },[diagram,width]);

  const compact = diagram.type === 'row';
  const description = diagram.description ?? [diagram.center,...diagram.nodes,diagram.footer].flatMap(node => node ?
    [masked(node) ? t('blank') : [node.label,node.sub].filter(Boolean).join(': ')] : []).join(' · ');
  return <figure ref={figure} className={`diagram diagram--${diagram.type}${compact ? ' diagram-row' : ''}`} data-layout={diagram.type}>
    <svg className="diagram-svg" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img"
      aria-labelledby={`${id}-title ${id}-desc`}>
      <title id={`${id}-title`}>{diagram.title || t('prompt')}</title>
      <desc id={`${id}-desc`}>{description}</desc>
      <defs><marker id={`${id}-arrow`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path className="diagram-arrow" d="M1 1l5 3-5 3"/>
      </marker></defs>
      {links.map(({path,arrow,kind},index) => <path key={index} className={`diagram-link${kind ? ` diagram-${kind}` : ''}`} d={path}
        markerEnd={arrow ? `url(#${id}-arrow)` : undefined}/>)}
      {cards.map(({node,key,x,y,w,h}) => {
        const secret = masked(node);
        const labelY = Math.max(inset,(h-(heights[key] ?? h-inset*2))/2);
        return <g key={key} transform={`translate(${x} ${y})`} data-tone={secret ? undefined : node.tone}
          className={secret ? 'diagram-masked' : node.hidden ? 'diagram-correct' : 'diagram-node'}>
          <rect className="diagram-card" width={w} height={h} rx={compact ? 7 : 11}/>
          {diagram.type === 'bars' && !secret && <rect className="diagram-bar" width={w * (node.value ?? 0) / 100} height={h} rx="10"/>}
          <foreignObject x={inset} y={labelY} width={Math.max(1,w-inset*2)} height={Math.max(1,h-labelY)}>
            <div className={`diagram-copy${compact ? ' diagram-row-label' : ''}`} data-diagram-key={key}>
              {!secret && node.icon && <svg className="diagram-icon" viewBox="0 0 24 24" aria-hidden="true"><path d={icons[node.icon]}/></svg>}
              <span className="diagram-label">{secret ? compact ? '■■■' : '?' : node.label}</span>
              {!secret && node.sub && <span className="diagram-sub">{node.sub}</span>}
            </div>
          </foreignObject>
        </g>;
      })}
    </svg>
  </figure>;
}
