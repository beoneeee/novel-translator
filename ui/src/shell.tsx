import * as React from "react"
import { createRoot, type Root } from "react-dom/client"
import { DropdownMenu } from "radix-ui"
import {
  ArrowRight, BookOpen, Bookmark, Check, ChevronDown, ChevronRight, CloudOff,
  Feather, FolderOpen, Heart, Images, Languages, LayoutGrid, Library, List, Plus, Search, Settings2,
} from "lucide-react"
import { Button } from "./components/ui/button"
import { Card, CardContent, CardFooter } from "./components/ui/card"
import { Input } from "./components/ui/input"
import { Badge } from "./components/ui/badge"
import "./styles.css"

type Workspace = "read" | "translate"
type Section = "novel" | "manga"
type Series = {
  id: string
  title: string
  source_lang?: string
  chapter_count?: number
  translated_count?: number
  model?: string
  provider?: string
  cover?: string
  content_type?: string
}
type Reading = { last?: { cid?: string; para?: number; total?: number; progress?:number; number?: number; at?: number }; bookmark?: { cid?: string; para?: number };library?:{favorite?:boolean;status?:string} }
type ReaderStats={chapters:number;goal:number;streak:number;minutes:number}
type ShellProps = {
  workspace: Workspace
  section: Section
  onSection: (section: Section, query?: string) => void
  readerOnly: boolean
  offline: boolean
  series: Series[]
  activeId?: string | null
  onWorkspace: (mode: Workspace) => void
  onTranslate: (section: Section) => void
  onRead: (section: Section) => void
  onHome: () => void
  onSeries: (id: string) => void
  onNew: () => void
  onPrefs: () => void
  stats:ReaderStats
  onGoal:(goal:number)=>void
}
type LibraryProps = {
  workspace: Workspace
  section: Section
  onSection: ShellProps["onSection"]
  query: string
  filter: string
  onQuery: (query: string) => void
  onFilter: (filter: string) => void
  onImport?: (tool: string) => void
  series: Series[]
  reading?: Record<string, Reading>
  offline: boolean
  packs?: Record<string, unknown>
  onSeries: (id: string) => void
  onResume: (id: string, cid: string) => void
  onNew: () => void
  layout:string
  onLayout:(layout:string)=>void
  onLibrary:(id:string,patch:{favorite?:boolean;status?:string})=>void
}

const languageNames: Record<string, string> = { en: "Anh", ja: "Nhật", zh: "Trung", ko: "Hàn" }
const number = (value?: number) => Math.max(0, Number(value) || 0)
const translated = (s: Series) => number(s.translated_count)
const total = (s: Series) => number(s.chapter_count)
const percentage = (s: Series) => total(s) ? Math.min(100, Math.round(translated(s) / total(s) * 100)) : 0
const chapterNumber = (cid: string) => Number.isFinite(Number(cid)) ? Number(cid).toLocaleString("vi-VN", { maximumFractionDigits: 2 }) : cid
const normalize = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[đĐ]/g, "d").toLocaleLowerCase("vi-VN")
const lastChapter = (state?: Reading) => state?.last?.cid || state?.bookmark?.cid
const kindOf = (s: Series): Section => s.content_type === "manga" ? "manga" : "novel"
const sectionTitle = (kind: Section) => kind === "manga" ? "Manga" : "Light Novel"
const coverTransitionName = (id: string) => `nt-cover-${Array.from(id).map(c => c.codePointAt(0)!.toString(16)).join("-")}`
const readProgress=(state?:Reading)=>{
  if(state?.library?.status==="done")return 100
  const value=state?.last?.progress
  return Math.min(100,Math.max(0,Math.round(typeof value==="number"&&Number.isFinite(value)?value:number(state?.last?.para)/Math.max(1,number(state?.last?.total))*100)))
}
function ProgressRing({value,label}: {value:number;label:string}) {
  return <span className="nt-progress-ring" role="img" aria-label={label}><svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="16"/><circle cx="20" cy="20" r="16" pathLength="100" strokeDasharray={`${Math.min(100,value)} 100`}/></svg><small>{Math.round(value)}%</small></span>
}
function ReadingStats({stats,onGoal}: Pick<ShellProps,"stats"|"onGoal">) {
  return <section className="nt-reading-stats" aria-label="Thống kê đọc trên thiết bị"><div><ProgressRing value={Math.min(100,stats.chapters/Math.max(1,stats.goal)*100)} label={`${stats.chapters}/${stats.goal} chương tuần này`}/><p><strong>{stats.chapters} chương</strong><small>đã đọc xong tuần này</small></p></div><p>{stats.streak} ngày liên tiếp · ≈ {stats.minutes} phút</p><label>Mục tiêu tuần<Input type="number" min={1} max={1000} value={stats.goal} onChange={e=>onGoal(Number(e.target.value))}/></label><small>Lưu trên thiết bị này. Thời gian là ước tính.</small></section>
}

function Brand({ onHome }: { onHome: () => void }) {
  return <button className="nt-brand" onClick={onHome} aria-label="Novel Translator — về thư viện">
    <span className="nt-brand-mark"><img src="/icons/pixel-cat.png" width={56} height={42} alt="" /></span>
    <span><strong>Novel Translator</strong><small>Không gian của những câu chuyện</small></span>
  </button>
}

function ModeMenu({ mode, active, section, series, onPick }: { mode: Workspace; active: boolean; section: Section; series: Series[]; onPick: (kind: Section) => void }) {
  const read = mode === "read"
  const label = read ? "Đọc truyện" : "Dịch truyện"
  return <DropdownMenu.Root>
    <DropdownMenu.Trigger asChild>
      <Button variant="ghost" className={`nt-mode ${read ? "nt-read-trigger" : "nt-translate-trigger"}${active ? " is-active" : ""}`} aria-pressed={active}>
        {read ? <BookOpen aria-hidden="true" /> : <Languages aria-hidden="true" />}<span className="nt-desktop-label">{label}{active && ` · ${sectionTitle(section)}`}</span><span className="nt-mobile-label">{read?"Đọc":"Dịch"}{active && ` · ${sectionTitle(section)}`}</span><ChevronDown className="nt-menu-chevron" aria-hidden="true" />
      </Button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal>
      <DropdownMenu.Content className={read ? "nt-translate-menu nt-read-menu" : "nt-translate-menu"} aria-label={read ? "Chọn khu đọc truyện" : "Chọn khu dịch truyện"} align={read ? "start" : "end"} sideOffset={8} collisionPadding={12} loop>
        <DropdownMenu.RadioGroup value={section}>
          {(["novel", "manga"] as Section[]).map(kind => <DropdownMenu.RadioItem key={kind} value={kind} className="nt-translate-item"
            {...(read ? { "data-read-section": kind } : { "data-translate-section": kind })} onSelect={() => onPick(kind)}>
            {kind === "manga" ? <Images aria-hidden="true" /> : <BookOpen aria-hidden="true" />}
            <span>{sectionTitle(kind)}</span><span className="nt-section-count">{series.filter(s => kindOf(s) === kind).length}</span>
            <span className="nt-menu-check"><DropdownMenu.ItemIndicator><Check aria-hidden="true" /></DropdownMenu.ItemIndicator></span>
          </DropdownMenu.RadioItem>)}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  </DropdownMenu.Root>
}

function WorkspaceSwitch({ workspace, section, series, readerOnly, onRead, onTranslate }: Pick<ShellProps, "workspace" | "section" | "series" | "readerOnly" | "onRead" | "onTranslate">) {
  // Máy chỉ đọc (điện thoại/offline): chỉ có menu Đọc truyện, không có khu dịch.
  if (readerOnly) return <div className="nt-reader-switch"><ModeMenu mode="read" active section={section} series={series} onPick={onRead} /></div>
  return <nav className="nt-workspace-switch" aria-label="Chọn không gian">
    <ModeMenu mode="read" active={workspace === "read"} section={section} series={series} onPick={onRead} />
    <ModeMenu mode="translate" active={workspace === "translate"} section={section} series={series} onPick={onTranslate} />
  </nav>
}

function Sidebar(props: ShellProps) {
  const managing = props.workspace === "translate" && !props.readerOnly
  const books=props.series.filter(s=>kindOf(s)===props.section)
  return <div className="nt-sidebar">
    <Brand onHome={props.onHome} />
    <div className="nt-side-group nt-side-books">
      <div className="nt-group-heading"><span className="nt-section-label">{managing ? `${sectionTitle(props.section).toUpperCase()} CỦA BẠN` : props.section==="manga"?"TỦ MANGA":"TỦ SÁCH LIGHT NOVEL"}</span><span className="nt-side-count">{books.length}</span></div>
      <Button variant="ghost" className={!props.activeId ? "nt-library-nav is-current" : "nt-library-nav"} onClick={props.onHome}>
        <Library aria-hidden="true" /><span>{managing ? "Tổng quan bản dịch" : "Tất cả truyện"}</span>
      </Button>
      <ul className="nt-recent-list">
        {books.slice(0, 8).map((s, i) => <li key={s.id}>
          <button className={props.activeId === s.id ? "nt-recent-book is-current" : "nt-recent-book"} onClick={() => props.onSeries(s.id)}>
            <span className={`nt-mini-cover nt-cover-${i % 5}`} aria-hidden="true">{s.cover ? <img src={coverUrl(s)} alt="" /> : <BookOpen size={14} />}</span>
            <span><strong>{s.title}</strong><small>{translated(s)} / {total(s)} chương</small></span>
          </button>
        </li>)}
      </ul>
      {!books.length && <p className="nt-side-empty">{managing ? "Tạo bộ truyện đầu tiên để bắt đầu dịch." : "Truyện của bạn sẽ xuất hiện ở đây."}</p>}
      {managing && <Button variant="outline" className="nt-new-series" onClick={props.onNew}><Plus aria-hidden="true" />Thêm bộ truyện</Button>}
    </div>
    {!managing&&<ReadingStats stats={props.stats} onGoal={props.onGoal}/>}
    <div className="nt-side-bottom"><span className="nt-local-dot" /><span>Thư viện cá nhân</span><Feather size={15} aria-hidden="true" /></div>
  </div>
}

function Header(props: ShellProps) {
  return <div className="nt-app-header">
    <button className="nt-header-crumb" onClick={props.onHome} aria-label="Về thư viện"><img className="nt-header-logo" src="/icons/pixel-cat.png" width={38} height={30} alt="" /><span>{props.workspace === "read" ? "Thư viện cá nhân" : "Không gian dịch"}</span></button>
    <div className="nt-header-switches"><WorkspaceSwitch {...props} /></div>
    <div className="nt-header-actions">
      {props.offline && <Badge variant="outline" className="nt-offline-label" role="status" aria-label="Đang ngoại tuyến"><CloudOff aria-hidden="true" /><span>Ngoại tuyến</span></Badge>}
      <Button variant="ghost" size="icon" className="nt-settings prefs-btn" aria-haspopup="dialog" aria-controls="prefs" aria-expanded="false" onClick={() => props.onPrefs()} aria-label="Cài đặt hiển thị"><Settings2 aria-hidden="true" /></Button>
    </div>
  </div>
}

const coverUrl = (s: Series) => `/api/series/${encodeURIComponent(s.id)}/images/${encodeURIComponent(s.cover || '')}`
function BookCover({ series, index }: { series: Series; index: number }) {
  if (series.cover) return <span className="nt-book-cover nt-uploaded-cover" style={{viewTransitionName: coverTransitionName(series.id)}} aria-hidden="true"><img src={coverUrl(series)} alt="" loading="lazy" /></span>
  return <span className={`nt-book-cover nt-cover-${index % 5}`} style={{viewTransitionName: coverTransitionName(series.id)}} aria-hidden="true">
    <span className="nt-cover-frame" />
    <span className="nt-cover-series">THƯ VIỆN CÁ NHÂN</span>
    <span className="nt-cover-flower"><svg viewBox="0 0 130 130" fill="none"><path d="M65 109V62m0 21c-24 0-35-14-35-31 23 0 35 13 35 31Zm0-11c0-27 14-41 35-41 0 24-12 41-35 41Zm0-9C43 45 40 25 55 12c18 13 22 31 10 51Z" stroke="currentColor" strokeWidth="1.15"/><circle cx="65" cy="65" r="51" stroke="currentColor" strokeWidth=".7" strokeDasharray="2 6"/></svg></span>
    <span className="nt-cover-title">{series.title}</span>
    <span className="nt-cover-bottom"><span>NOVEL TRANSLATOR</span><svg viewBox="0 0 12 12" width="9" height="9"><path d="m6 0 1.5 4.5L12 6l-4.5 1.5L6 12 4.5 7.5 0 6l4.5-1.5Z" fill="currentColor" /></svg></span>
  </span>
}

function BookCard({ s, index, state, onSeries, onResume,onLibrary }: { s: Series; index: number; state?: Reading; onSeries: LibraryProps["onSeries"]; onResume: LibraryProps["onResume"];onLibrary:LibraryProps["onLibrary"] }) {
  const cid = lastChapter(state)
  return <Card className="nt-book-card">
    <CardContent className="nt-book-content">
      <Button variant="ghost" className="nt-book-open" onClick={() => onSeries(s.id)} aria-label={`Mở mục lục ${s.title}`}>
        <BookCover series={s} index={index} />
        <span className="nt-book-meta"><span>{languageNames[s.source_lang || ""] || "Bản dịch"}{s.source_lang ? " → Việt" : ""}</span><span>{kindOf(s)==="manga"?`${translated(s)}/${total(s)}`:total(s)} chương</span></span>
        <span className="nt-book-title">{s.title}</span>
      </Button>
    </CardContent>
    <CardFooter className="nt-book-footer">
      {cid ? <Button variant="secondary" className="nt-resume-button" onClick={() => onResume(s.id, cid)}><Bookmark aria-hidden="true" /><span>Đọc tiếp chương {chapterNumber(cid)}</span><ArrowRight aria-hidden="true" /></Button>
        : <Button variant="ghost" className="nt-resume-button" onClick={() => onSeries(s.id)}><span>Đọc truyện</span><ArrowRight aria-hidden="true" /></Button>}
    </CardFooter>
    <div className="nt-book-actions"><Button variant="ghost" size="icon" aria-label={`Yêu thích ${s.title}`} aria-pressed={!!state?.library?.favorite} onClick={()=>onLibrary(s.id,{favorite:!state?.library?.favorite})}><Heart aria-hidden="true" fill={state?.library?.favorite?"currentColor":"none"}/></Button><label><span className="sr-only">Trạng thái {s.title}</span><select aria-label={`Trạng thái ${s.title}`} value={state?.library?.status||"none"} onChange={e=>onLibrary(s.id,{status:e.target.value})}><option value="none">Chưa phân loại</option><option value="reading">Đang đọc</option><option value="want">Muốn đọc</option><option value="done">Đã xong</option></select></label></div>
  </Card>
}

function TranslationRows({ series, onSeries }: Pick<LibraryProps, "series" | "onSeries">) {
  return <Card className="nt-studio-list"><div className="nt-studio-list-head"><span>Bộ truyện</span><span>Tiến độ dịch</span><span /></div>
    {series.map((s, i) => <div className="nt-studio-row" key={s.id}>
      <Button variant="ghost" className="nt-studio-title" onClick={() => onSeries(s.id)}><span className={`nt-mini-cover nt-cover-${i % 5}`} aria-hidden="true">{s.cover ? <img src={coverUrl(s)} alt="" /> : <BookOpen />}</span><span><strong>{s.title}</strong><small>{languageNames[s.source_lang || ""] || "Nguồn"} → Việt{s.model ? ` · ${s.model}` : ""}</small></span></Button>
      <div className="nt-translation-progress"><span><b>{translated(s)}</b> / {total(s)} chương <small>{percentage(s)}%</small></span><progress value={translated(s)} max={Math.max(1, total(s))} aria-label={`Tiến độ dịch ${s.title}`} /></div>
      <Button variant="outline" className="nt-manage-button" onClick={() => onSeries(s.id)}>Quản lý<ChevronRight aria-hidden="true" /></Button>
    </div>)}
  </Card>
}

function LibraryView(props: LibraryProps) {
  const {query,filter,onQuery:setQuery,onFilter:setFilter}=props
  const books=props.series.filter(s=>kindOf(s)===props.section)
  const other:Section=props.section==="manga"?"novel":"manga"
  const otherMatches=query.trim()?props.series.filter(s=>kindOf(s)===other&&normalize(s.title).includes(normalize(query))).length:0
  const managing = props.workspace === "translate"
  const compactNovel = !managing && props.section === "novel"
  const openBook = (id: string) => {
    if (managing || !document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) { props.onSeries(id); return }
    document.documentElement.dataset.coverTransition="true"
    const transition=document.startViewTransition(async()=>{ await props.onSeries(id) })
    transition.ready.catch(()=>{});transition.finished.finally(()=>{delete document.documentElement.dataset.coverTransition}).catch(()=>{})
  }
  const unfinished = books.filter(s => translated(s) < total(s)).length
  const visible = books.filter(s => normalize(s.title).includes(normalize(query)) && (filter === "all" || (managing ? translated(s) < total(s) : filter==="favorite"?!!props.reading?.[s.id]?.library?.favorite:filter==="active"?!!lastChapter(props.reading?.[s.id]):props.reading?.[s.id]?.library?.status===filter)))
  const continuing=books.filter(s=>lastChapter(props.reading?.[s.id])&&props.reading?.[s.id]?.library?.status!=="done").sort((a,b)=>number(props.reading?.[b.id]?.last?.at)-number(props.reading?.[a.id]?.last?.at)).slice(0,4)
  const hour=new Date().getHours(),greeting=hour<5?"Chào buổi đêm":hour<11?"Chào buổi sáng":hour<14?"Chào buổi trưa":hour<18?"Chào buổi chiều":"Chào buổi tối"
  const sum = (field: "chapter_count" | "translated_count") => books.reduce((n, s) => n + number(s[field]), 0)
  const layoutControls=!managing&&<div className="nt-layout-switch" aria-label="Cách hiển thị"><Button variant="ghost" size="icon" aria-label="Dạng lưới" aria-pressed={props.layout!=="list"} onClick={()=>props.onLayout("grid")}><LayoutGrid aria-hidden="true"/></Button><Button variant="ghost" size="icon" aria-label="Dạng danh sách" aria-pressed={props.layout==="list"} onClick={()=>props.onLayout("list")}><List aria-hidden="true"/></Button></div>
  const searchControl=<label className="nt-library-search"><Search size={17} aria-hidden="true" /><Input value={query} onChange={e => setQuery(e.target.value)} placeholder={props.section==="manga"?"Tìm manga…":"Tìm light novel…"} aria-label={`Tìm ${sectionTitle(props.section)}`} /></label>
  return <div className={`nt-library home ${managing ? "nt-studio-home" : "nt-reading-home"} ${compactNovel?"nt-novel-library":""}`}>
    <header className="nt-library-heading">
      <div><span className="nt-eyebrow">{managing ? "QUẢN LÝ BẢN DỊCH" : "GÓC ĐỌC CỦA BẠN"}</span><h1>{managing ? "Xưởng dịch" : "Thư viện"} {sectionTitle(props.section)}<span className="nt-heading-dot">.</span></h1>
        {compactNovel?<p className="nt-library-greeting">{greeting}{continuing[0]?` — đọc tiếp ${continuing[0].title} nhé?`:" — chọn một câu chuyện cho hôm nay."}</p>:<p>{managing ? "Nhập nội dung, dịch và hoàn thiện từng bộ truyện." : "Chọn một câu chuyện và tiếp tục ở nơi bạn đã dừng."}</p>}</div>
      {managing && <Button className="nt-primary-action" onClick={props.onNew}><Plus aria-hidden="true" />Thêm bộ truyện</Button>}
    </header>
    {!managing&&!compactNovel&&<p className="nt-library-greeting">{greeting}{continuing[0]?` — đọc tiếp ${continuing[0].title} nhé?`:" — chọn một câu chuyện cho hôm nay."}</p>}
    {!managing&&!!continuing.length&&<section className="nt-continue" aria-label="Đọc tiếp"><h2>Đọc tiếp</h2><div>{continuing.map(s=>{const state=props.reading?.[s.id],value=readProgress(state);return <Button key={s.id} variant="outline" className="nt-continue-book" onClick={()=>props.onResume(s.id,lastChapter(state)!)}><span className="nt-continue-cover">{s.cover?<img src={coverUrl(s)} alt=""/>:<BookOpen aria-hidden="true"/>}</span><span><strong>{s.title}</strong><small>Chương {state?.last?.number??chapterNumber(lastChapter(state)!)} · {value}% chương</small></span><ProgressRing value={value} label={`${value}% chương đang đọc`}/></Button>})}</div></section>}
    {managing&&props.onImport&&<section className="nt-import-tools" aria-label={`Nhập ${sectionTitle(props.section)}`}>
      <span>Nhập chương vào bộ truyện</span><div>{(props.section==="manga"?[["files","CBZ / ZIP"],["folder","Thư mục FMD2"],["mangadex","MangaDex"],["web","Tiện ích Chrome"]]:[["epub","File EPUB"],["web","Link chương"],["paste","Văn bản"]]).map(([tool,label])=><Button key={tool} variant="outline" data-import={tool} onClick={()=>props.onImport?.(tool)}>{label}<ChevronRight aria-hidden="true"/></Button>)}</div>
    </section>}
    {managing && <div className="nt-studio-stats" aria-label="Thống kê bản dịch">
      <Card><span className="nt-stat-icon"><Library aria-hidden="true" /></span><div><span>Bộ truyện</span><strong>{books.length}</strong></div></Card>
      <Card><span className="nt-stat-icon"><BookOpen aria-hidden="true" /></span><div><span>Chương đã dịch</span><strong>{sum("translated_count").toLocaleString("vi-VN")}</strong></div></Card>
      <Card><span className="nt-stat-icon"><Languages aria-hidden="true" /></span><div><span>Chương cần hoàn thiện</span><strong>{Math.max(0, sum("chapter_count") - sum("translated_count")).toLocaleString("vi-VN")}</strong></div></Card>
    </div>}
    <div className="nt-library-toolbar">
      <div className="nt-filter-tabs" aria-label="Lọc bộ truyện">
        <Button variant="ghost" className={filter === "all" ? "is-active" : ""} aria-pressed={filter === "all"} onClick={() => setFilter("all")}>Tất cả<span>{books.length}</span></Button>
        {managing?<Button variant="ghost" className={filter === "active" ? "is-active" : ""} aria-pressed={filter === "active"} onClick={() => setFilter("active")}>Chưa hoàn tất<span>{unfinished}</span></Button>:([['favorite','Yêu thích'],['want','Muốn đọc'],['done','Đã xong']] as const).map(([kind,label])=><Button key={kind} variant="ghost" data-library-filter={kind} className={filter===kind?"is-active":""} aria-pressed={filter===kind} onClick={()=>setFilter(kind)}>{label}<span>{books.filter(s=>kind==="favorite"?props.reading?.[s.id]?.library?.favorite:props.reading?.[s.id]?.library?.status===kind).length}</span></Button>)}
      </div>
      {compactNovel?<div className="nt-library-search-row">{searchControl}{layoutControls}</div>:<>{layoutControls}{searchControl}</>}
    </div>
    {!books.length ? <div className="nt-library-empty"><span><FolderOpen aria-hidden="true" /></span><h2>{props.section==="manga"?"Chưa có manga nào.":"Chưa có light novel nào…"}</h2><p>{props.section==="manga"?"Nhập CBZ/thư mục từ FMD2 hoặc MangaDex trong Xưởng dịch Manga.":managing?"Tạo bộ truyện rồi nhập EPUB, link chương hoặc văn bản.":"Thêm và dịch truyện trong Xưởng dịch Light Novel."}{props.offline&&" Mở app khi server đang chạy để cập nhật thư viện."}</p>{managing && <Button onClick={props.onNew}><Plus aria-hidden="true" />Tạo bộ truyện</Button>}{!!otherMatches&&<Button className="nt-cross-results" variant="outline" onClick={()=>props.onSection(other,query)}>Có {otherMatches} kết quả trong {sectionTitle(other)} →</Button>}</div>
      : !visible.length ? <div className="nt-library-empty"><Search aria-hidden="true" /><h2>Chưa tìm thấy truyện phù hợp</h2><p>Thử một tên khác hoặc xem tất cả truyện trong khu này.</p>{!!otherMatches&&<Button className="nt-cross-results" variant="outline" onClick={()=>props.onSection(other,query)}>Có {otherMatches} kết quả trong {sectionTitle(other)} →</Button>}<Button variant="outline" onClick={() => { setQuery(""); setFilter("all") }}>Xem tất cả truyện</Button></div>
        : managing ? <TranslationRows series={visible} onSeries={props.onSeries} />
          : <div className={`nt-book-grid ${props.section==="manga"?"nt-manga-grid":""} ${props.layout==="list"?"nt-list-layout":""}`}>{visible.map((s, i) => <BookCard s={s} index={i} state={props.reading?.[s.id]} key={s.id} onSeries={openBook} onResume={props.onResume} onLibrary={props.onLibrary}/>)}</div>}
    {!!books.length && <footer className="nt-library-note"><Check size={14} aria-hidden="true" /><span>{managing ? "Mỗi bộ truyện có văn phong, thuật ngữ và cấu hình dịch riêng." : "Vị trí đọc và dấu trang được ghi nhớ khi bạn đọc."}</span></footer>}
  </div>
}

const mounts = new Map<string, { node: HTMLElement; root: Root }>()
function mount(id: string, element: React.ReactNode) {
  const node = document.getElementById(id)
  const previous = mounts.get(id)
  if (previous && previous.node !== node) { previous.root.unmount(); mounts.delete(id) }
  if (!node) return
  let active = mounts.get(id)
  if (!active) { active = { node, root: createRoot(node) }; mounts.set(id, active) }
  active.root.render(element)
}
function unmountLibrary() {
  const active = mounts.get("library-root")
  if (active) { active.root.unmount(); mounts.delete("library-root") }
}
const NTUI = {
  renderShell(props: ShellProps) { mount("side", <Sidebar {...props} />); mount("app-header", <Header {...props} />) },
  renderLibrary(props: LibraryProps) { mount("library-root", <LibraryView {...props} />) },
  unmountLibrary,
}
declare global { interface Window { NTUI: typeof NTUI } }
window.NTUI = NTUI
