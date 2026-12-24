import type { PointerEvent } from 'react'
import { Brand } from './ui'

function Balance() {
  return (
    <g stroke="#ffcb99" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M310 125v54m-9 1h18m-24 4h30" />
      <g className="balance-beam">
        <path d="M264 147q10 4 22-3t24-5q12-2 24 5t22 3" />
        {[271, 349].map(x => (
          <g key={x} transform={`translate(${x} 148)`}>
            <g className="balance-pan">
              <path d="M-14 21 0 0l14 21" strokeWidth="1.3" />
              <path d="M-15 21h30q-4 8-15 8t-15-8Z" fill="#ffc186" fillOpacity=".32" />
            </g>
          </g>
        ))}
      </g>
      <circle cx="310" cy="139" r="4" fill="#353762" />
      <path d="m310 117 4 6-4 6-4-6Z" fill="#ffce9f" />
    </g>
  )
}

function Facade() {
  return (
    <g strokeLinejoin="round">
      <path d="M99 196 310 87l211 109v12H99Z" fill="url(#court-stone)" strokeWidth="1.6" />
      <path d="m115 195 195-100 195 100Z" fill="#282e60" />
      <path d="m143 189 167-85 167 85Z" opacity=".38" />
      <path d="M99 201h422m-407 7v9h392v-9m-388 14h384" />
      {Array.from({ length: 37 }, (_, i) =>
        <path key={i} d={`M${130 + 10 * i} 211v3`} opacity=".7" strokeWidth="3" />
      )}
      <Balance />
      <path d="M135 224h350v137H135Z" fill="#20234c" stroke="none" />
      {[178, 244, 310, 376, 442].map((x, i) => (
        <g key={x} transform={`translate(${x} 360)`}>
          <path d="M-14 0v-82a14 14 0 0 1 28 0V0" strokeOpacity=".48" fill="url(#court-light)"
            className="court-window" style={{ animationDelay: `${-i * 0.7}s` }} />
          <path d="M0 0v-94m-14 15h28" stroke="#252748" />
        </g>
      ))}
      {[145, 211, 277, 343, 409, 475].map(x => (
        <g key={x} transform={`translate(${x} 224)`} fill="url(#court-stone)">
          <path d="M-22 0h44v5h-44Zm3 5h38l-5 8h-28ZM-13 17h26l2 107h-30Z" />
          <path d="M-15 13h30v4h-30Zm-2 111h34v5h-34Zm-4 5h42v6h-42Z" />
          <path d="M-8 20l-1 101m6-101v101M3 20v101m5-101 1 101" opacity=".66" />
        </g>
      ))}
      <path d="M115 359h390v8H115Zm-13 8h416v9H102Zm-14 9h444v9H88Zm-14 9h472v9H74Z"
        fill="url(#court-stone)" />
      <path d="M28 394h564M68 400h484m-390 8h296" opacity=".72" />
      <path className="court-trace" d="M64 394h492M99 196 310 87l211 109" stroke="#ffcd9b" strokeWidth="2.6" />
    </g>
  )
}

function Drawing() {
  return (
    <svg className="architecture" viewBox="0 0 620 438" fill="none" aria-hidden="true" stroke="#cbd4ff">
      <defs>
        <linearGradient id="court-stone">
          <stop stopColor="#93a8f9" stopOpacity=".44" />
          <stop offset=".5" stopColor="#858be1" stopOpacity=".2" />
          <stop offset="1" stopColor="#333466" />
        </linearGradient>
        <linearGradient id="court-light" x2="0" y2="1">
          <stop stopColor="#ffe1ba" />
          <stop offset="1" stopColor="#ed9766" stopOpacity=".08" />
        </linearGradient>
        <radialGradient id="court-halo">
          <stop stopColor="#aca8ff" stopOpacity=".55" />
          <stop offset="1" stopColor="#8287ff" stopOpacity="0" />
        </radialGradient>
      </defs>
      <g className="court-sky">
        <circle cx="310" cy="212" r="211" stroke="none" fill="url(#court-halo)" />
        <circle cx="310" cy="212" r="174" strokeOpacity=".25" />
        <g className="court-orbit">
          <circle cx="310" cy="212" r="193" strokeDasharray="2 8" strokeOpacity=".55" />
          <circle cx="310" cy="212" r="184" strokeDasharray="128 450" stroke="#ffca9d" strokeOpacity=".65" />
          <circle cx="310" cy="28" r="4" fill="#ffd2a5" stroke="none" />
          <circle cx="310" cy="396" r="4" fill="#ffd2a5" stroke="none" />
        </g>
        <path d="M310 8v78M40 195h540M80 125v285M540 125v285M46 359h528"
          strokeDasharray="4 6" opacity=".35" />
        {[ [86, 138], [192, 61], [410, 37], [520, 151], [566, 286], [55, 312] ].map(([x, y], i) => (
          <path key={x} d="M0-8 1.6-1.6 8 0 1.6 1.6 0 8-1.6 1.6-8 0-1.6-1.6Z"
            transform={`translate(${x} ${y})`} stroke="none" fill="#ffcfab"
            className="court-star" style={{ animationDelay: `${-i * 0.8}s` }} />
        ))}
      </g>
      <Facade />
    </svg>
  )
}

export function Courthouse() {
  function follow(event: PointerEvent<HTMLDivElement>) {
    if (event.pointerType === 'touch' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const panel = event.currentTarget
    const bounds = panel.getBoundingClientRect()
    const x = (event.clientX - bounds.left) / bounds.width - 0.5
    const y = (event.clientY - bounds.top) / bounds.height - 0.5
    panel.style.setProperty('--tilt', `${x * 22}deg`)
    panel.style.setProperty('--sky-x', `${x * 28}px`)
    panel.style.setProperty('--sky-y', `${y * 18}px`)
    panel.style.setProperty('--pointer-x', `${event.clientX - bounds.left}px`)
    panel.style.setProperty('--pointer-y', `${event.clientY - bounds.top}px`)
  }

  function reset(event: PointerEvent<HTMLDivElement>) {
    for (const key of ['--tilt', '--sky-x', '--sky-y', '--pointer-x', '--pointer-y']) event.currentTarget.style.removeProperty(key)
  }

  return (
    <div className="frontispiece" onPointerMove={follow} onPointerLeave={reset}>
      <div className="cursor-trail" aria-hidden="true"><i /><i /><i /><i /></div>
      <div className="gateway-brand">
        <Brand />
      </div>
      <div className="frontispiece-copy">
        <p className="eyebrow">CASEAXIS · LEGAL OPERATIONS</p>
        <h2 className="font-editorial font-bold tracking-wider">法律诉讼工作台</h2>
        <p className="frontispiece-lede">让每一份证据都有出处，让每一个决定都可回查。</p>
        <div className="gateway-highlights" aria-label="工作台能力">
          <span><b>01</b>证据与事实</span>
          <span><b>02</b>法律研究</span>
          <span><b>03</b>论证与策略</span>
        </div>
      </div>
      <div className="live-console" aria-label="工作台状态概览">
        <div className="console-top"><span className="console-pulse" /> CASEAXIS COMMAND CENTER <em>LIVE</em></div>
        <div className="console-grid">
          <div><small>ACTIVE CASES</small><strong>08</strong><span>+12.4%</span></div>
          <div><small>EVIDENCE INDEX</small><strong>98.6%</strong><span>READY</span></div>
          <div><small>WORKFLOW STATUS</small><strong className="ready">ONLINE</strong><span>LOCAL SECURE</span></div>
        </div>
        <div className="console-lines"><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /></div>
      </div>
      <Drawing />
      <div className="frontispiece-foot"><span>安全的本地办案环境</span><span className="status-dot">服务就绪</span></div>
    </div>
  )
}
