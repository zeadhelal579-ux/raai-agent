// Browser-only showcase adapter. All records and numbers are fictional demonstration data.
import { ApiError } from "./api";
import type { Backup, Batch, Change, ChatDetails, DocumentDetails, Evidence, Fact, Folder, Job, Preferences, Requirement, Result, Scan, Task } from "./api";
const key = "raai-portfolio-v1";
const now = () => new Date().toISOString();
const id = () => crypto.randomUUID().replaceAll("-", "");
const page = <T>(items: T[]) => ({ items, next_cursor: null });
const topics = [
  ["01-product", "Product overview.md", "RAAI combines livestock monitoring, farm dashboards and alerts. The demo prototype supports animal identification and daily health observations."],
  ["02-validation", "Pilot validation.csv", "The illustrative pilot covers 12 farms, with 84 monitored animals and 16 farmer feedback interviews."],
  ["02-validation", "Field interview notes.txt", "Farm operators prioritize actionable alerts, low maintenance devices and understandable weekly reports."],
  ["03-market", "Market research.md", "The proposed target segments are small dairy farms, veterinary teams and larger livestock operators. Market size requires independent validation."],
  ["03-market", "Competitor comparison.md", "The demo positions RAAI around Arabic-first workflows, offline-friendly monitoring and evidence-linked reports."],
  ["04-business", "Business model canvas.md", "Potential revenue streams include subscription dashboards, monitoring device setup and veterinary partnerships. All pricing assumptions are illustrative."],
  ["04-business", "Pricing scenarios.csv", "Illustrative monthly pricing assumptions: basic 300 EGP, professional 600 EGP and enterprise 1200 EGP."],
  ["04-business", "Partnership plan.txt", "Potential channels include agricultural cooperatives, veterinary clinics and local equipment distributors."],
  ["05-technology", "System architecture.md", "Device observations pass through an ingestion layer into a knowledge store, analytics and role-specific dashboards."],
  ["05-technology", "Model evaluation.csv", "The synthetic validation sample includes 240 labelled observations, 180 used for training and 60 for testing."],
  ["06-roadmap", "Pilot roadmap.md", "Phase one focuses on instrumentation, phase two on feedback and phase three on measured field validation."],
  ["06-roadmap", "Risk register.md", "Key risks include noisy sensor data, limited connectivity, device maintenance and ambiguity in field labels."],
  ["07-financials", "Budget scenarios.csv", "Illustrative prototype budget: sensor hardware 18000 EGP, connectivity 6000 EGP, testing 9000 EGP."],
  ["07-financials", "Cost assumptions.md", "Prototype costs are planning assumptions, subject to supplier confirmation. Revenue projections require actual adoption evidence."],
  ["08-research", "Research questions.md", "Research priorities include signal reliability, user workflow adoption and independent outcome validation."],
  ["08-research", "Evidence checklist.txt", "Every proposal should identify source, revision, location, measurement context and known gaps before publication."],
] as const;
type Store = { folders: Folder[]; documents: DocumentDetails[]; evidence: Evidence[]; facts: Fact[]; changes: Change[]; chats: ChatDetails[]; jobs: Job[]; backups: Backup[]; batches: Batch[]; scans: Scan[]; snapshot: string; prefs: Preferences };
const nameOf = (s:string) => s.split("/").at(-1) || s;
function makeEvidence(doc:DocumentDetails, excerpt:string, index:number, value?:string):Evidence {
  return {evidence_id:id(),locator:"Section "+index,excerpt,source_name:doc.display_name,preview_url:"",document_id:doc.document_id,document_revision_id:doc.revisions[0].document_revision_id,kind:value!==undefined?"cell":doc.format,source_published_at:"2026-10-01",observed_at:now(),unit_state:"parsed",warning:null,distribution:"normal",typed_data:value===undefined?{}:{value}};
}
function seed():Store {
  const folders:Folder[]=[{folder_id:"root",display_name:"Sources",relative_path:""},...Array.from(new Set(topics.map(x=>x[0]))).map(x=>({folder_id:x,display_name:x,relative_path:x}))];
  const documents:DocumentDetails[]=[];const evidence:Evidence[]=[];
  for(const [folder,name,excerpt] of topics){
    const rev=id(),doc:DocumentDetails={document_id:id(),display_name:name,relative_path:folder+"/"+name,status:"current",format:name.split(".").at(-1)!,distribution:"normal",observed_at:now(),folder_id:folder,revisions:[{document_revision_id:rev,parse_run_id:id(),original_path:folder+"/"+name,status:"parsed",coverage:{units:1,parsed:1},samples:[],warnings:[]}]};
    const ev=makeEvidence(doc,excerpt,1);evidence.push(ev);doc.revisions[0].samples=[ev];documents.push(doc);
  }
  const financial=documents.find(x=>x.display_name==="Budget scenarios.csv")!;
  for(const value of ["18000","6000","9000"]){const ev=makeEvidence(financial,"Illustrative budget line: "+value+" EGP",evidence.length+1,value);evidence.push(ev);financial.revisions[0].samples!.push(ev);}
  const facts:Fact[]=[
    {fact_revision_id:id(),fact_key:"Illustrative pilot farms",scope_key:"Sample pilot",value:"12",unit:"farms",period:"2026",effective_date:"2026-10-01",category:"validation",evidence_id:evidence[1].evidence_id,locator_json:"Section 1"},
    {fact_revision_id:id(),fact_key:"Illustrative basic subscription",scope_key:"Pricing scenario",value:"300",unit:"EGP/month",period:"2026",effective_date:"2026-10-01",category:"business",evidence_id:evidence[6].evidence_id,locator_json:"Section 1"},
    {fact_revision_id:id(),fact_key:"Synthetic validation observations",scope_key:"Prototype evaluation",value:"240",unit:"observations",period:"2026",effective_date:"2026-10-01",category:"technology",evidence_id:evidence[9].evidence_id,locator_json:"Section 1"}
  ];
  const snapshot="demo-knowledge-004";
  const prefs:Preferences={workspace_root:"Browser demo / Sample library",profile:{runtime_base_url:"http://127.0.0.1:11445",model_tag:"qwen3.5:9b-q4_K_M",model_digest:"demo-model",context_tokens:8192,thinking_mode:false,model_timeout_seconds:180},ui_language:"en",output_language:"en",max_file_mib:20,max_batch_mib:50,ocr_installed:false};
  const changes:Change[]=[{change_set_id:id(),base_snapshot_id:snapshot,status:"pending",plan_version:1,created_at:now(),applied_snapshot_id:null,items:[{item_id:id(),entity:"fact",decision:"pending",row_version:1,applied:0,before:{...facts[1]},after:{...facts[1],value:"350",period:"2027",note:"Illustrative revised pricing scenario"}}]}];
  const state:Store={folders,documents,evidence,facts,changes,chats:[],jobs:[],backups:[],batches:[],scans:[],snapshot,prefs};
  const c:ChatDetails={chat_id:id(),title:"Pilot and business model",snapshot_id:snapshot,created_at:now(),messages:[],attachments:[],next_cursor:null};
  state.chats.push(c);
  const question="Summarize the project concept and pilot evidence.";
  c.messages.push({message_id:id(),body:question,task:makeTask(state,question,false,"en",null)});
  return state;
}
function makeResult(state:Store,question:string,requirements:Requirement[],language:string,limit:number|null):Result {
  const terms=question.toLowerCase().split(/[\s.,?]+/).filter(x=>x.length>2);
  const ranked=state.evidence.map(e=>({e,score:terms.filter(t=>(e.excerpt+" "+e.source_name).toLowerCase().includes(t)).length})).sort((a,b)=>b.score-a.score);
  const choices=ranked.filter(x=>x.score>0).slice(0,4).map(x=>x.e);
  const selected=choices.length?choices:state.evidence.slice(0,3);
  const header=language==="ar"?"## مسودة تجريبية مستندة إلى مصادر العرض":"## Demonstration draft from sample evidence";
  const intro=language==="ar"?"النتائج التالية من بيانات العرض الوهمية فقط.":"The following excerpts describe fictional sample records in this portfolio demo.";
  let markdown=header+"\n\n"+intro+"\n\n"+selected.map(e=>"### "+e.source_name+"\n"+e.excerpt+" [evidence:"+e.evidence_id+"]").join("\n\n");
  if(limit&&markdown.split(/\s+/).length>limit)markdown=header+"\n\n"+selected[0].excerpt+" [evidence:"+selected[0].evidence_id+"]";
  return {result_status:"needs_review",markdown,result_revision_id:id(),review_state:"draft",coverage:{sections:requirements.map(r=>({...r,state:choices.length?"partial":"missing",issues:["sample_evidence_only"],evidence_ids:selected.map(x=>x.evidence_id)})),issues:["demonstration_not_live_model"],word_count:markdown.split(/\s+/).length,word_limit:limit}};
}
function makeTask(state:Store,question:string,manual:boolean,language:string,limit:number|null):Task {
  const canvas=/\bbmc\b|business model canvas|نموذج العمل/i.test(question);
  const outline=language==="ar"?["شرائح العملاء","القيمة المقترحة","القنوات","علاقات العملاء","مصادر الإيرادات","الموارد الرئيسية","الأنشطة الرئيسية","الشراكات الرئيسية","هيكل التكاليف"]:["Customer segments","Value proposition","Channels","Customer relationships","Revenue streams","Key resources","Key activities","Key partners","Cost structure"];
  const requirements=(canvas?outline:[question]).map(label=>({requirement_id:id(),label,required:true}));
  const writing_guide=canvas?{title_en:"Business Model Canvas",title_ar:"نموذج العمل التجاري"}:undefined;
  return {task_id:id(),state:manual?"awaiting_task_review":"completed",job_id:null,row_version:1,snapshot_id:state.snapshot,spec:{requirements,word_limit:limit,writing_guide},result:manual?null:makeResult(state,question,requirements,language,limit)};
}
let state:Store;
try { const saved=sessionStorage.getItem(key); state=saved?JSON.parse(saved):seed(); } catch { state=seed(); }
function save(){sessionStorage.setItem(key,JSON.stringify(state))}
const fail=(message:string,code="DEMO_REQUEST")=>{throw new ApiError(code,message,400)};
function job(type:string):Job{const j:Job={job_id:id(),job_type:type,state:"completed",stage:"completed",error_code:null,cancel_requested:0};state.jobs.unshift(j);return j}
const findTask=(taskId:string)=>state.chats.flatMap(c=>c.messages).find(m=>m.task.task_id===taskId);
export function demoSourceUrl(text:string){return URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"}))}
async function handle(path:string,method:string,data?:object):Promise<unknown>{
  const url=new URL(path,"http://demo.local");const parts=url.pathname.split("/").filter(Boolean);const [resource,a,b,c,d]=parts;
  const payload=data as Record<string,any> | undefined;
  if(resource==="session"){
    if(method==="GET"&&sessionStorage.getItem(key+"-auth")!=="1")throw new ApiError("SESSION_REQUIRED","Open the demonstration workspace.",401);
    if(method==="POST"){if(payload?.launch_secret!=="12345")throw new ApiError("INVALID_CODE","Use demo launch code 12345.",401);sessionStorage.setItem(key+"-auth","1");}
    if(method==="DELETE"){sessionStorage.removeItem(key+"-auth");return undefined;}
    return {csrf_token:"demo"};
  }
  if(resource==="workspace")return {active_snapshot_id:state.snapshot,documents:state.documents.filter(x=>x.status==="current").length,pending_changes:state.changes.filter(x=>x.status==="pending").length,worker_status:"demo",model_tag:state.prefs.profile.model_tag};
  if(resource==="settings"){
    if(a==="model-test"){const j=job("demo_model_test");j.model={model_digest:"demo-only",runtime_version:"browser simulation"};return {job_id:j.job_id}}
    if(method==="PATCH"){if(payload?.profile)state.prefs.profile={...payload.profile,model_digest:"demo-only"};if(payload?.ui_language)state.prefs.ui_language=payload.ui_language;if(payload?.output_language)state.prefs.output_language=payload.output_language;}
    return state.prefs;
  }
  if(resource==="folders"){if(method==="POST"){const parent=state.folders.find(x=>x.folder_id===payload?.parent_id);const folder={folder_id:id(),display_name:payload?.name,relative_path:[parent?.relative_path,payload?.name].filter(Boolean).join("/")};state.folders.push(folder);return folder;}return page(state.folders);}
  if(resource==="folder-suggestion")return {suggestion:null};
  if(resource==="documents"){
    if(a){const doc=state.documents.find(x=>x.document_id===a);if(!doc)fail("Source not found.");return doc;}
    const folder=url.searchParams.get("folder_id"),status=url.searchParams.get("status"),type=url.searchParams.get("type");
    return page(state.documents.filter(x=>(!folder||x.folder_id===folder)&&(!status||status==="all"||x.status===status)&&(!type||x.format===type)));
  }
  if(resource==="evidence"){const ev=state.evidence.find(x=>x.evidence_id===a);if(!ev)throw new ApiError("NOT_FOUND","Evidence not found.",404);return {...ev,preview_url:demoSourceUrl(ev.excerpt)};}
  if(resource==="search"){const terms=(url.searchParams.get("query")||"").toLowerCase().split(/\s+/).filter(Boolean);const folder=url.searchParams.get("folder_id");return page(state.evidence.filter(e=>{const doc=state.documents.find(x=>x.document_id===e.document_id);return doc?.status==="current"&&(!folder||doc.folder_id===folder)&&terms.some(t=>(e.excerpt+" "+e.source_name).toLowerCase().includes(t));}));}
  if(resource==="chats"){
    if(!a){if(method==="POST"){const chat:ChatDetails={chat_id:id(),title:"New conversation",snapshot_id:state.snapshot,created_at:now(),messages:[],attachments:[],next_cursor:null};state.chats.unshift(chat);return chat;}return page(state.chats.map(({messages,attachments,next_cursor,...c})=>c));}
    const chat=state.chats.find(x=>x.chat_id===a);if(!chat)throw new ApiError("NOT_FOUND","Chat not found.",404);
    if(b==="tasks"){const question=String(payload?.message??"");const task=makeTask(state,question,Boolean(payload?.review_requirements),payload?.output_language||"en",payload?.word_limit??null);chat.messages.push({message_id:id(),body:question,task});if(chat.title==="New conversation")chat.title=question.slice(0,60);if(payload?.snapshot_id)chat.snapshot_id=state.snapshot;return task;}
    if(b==="attachments"&&data instanceof FormData){const f=data.get("file");const j=job("demo_attachment");const attachment={attachment_id:id(),filename:f instanceof File?f.name:"Sample attachment",status:"parsed",role:String(data.get("role")),job_id:j.job_id};chat.attachments.push(attachment);return attachment;}
    if(method==="PATCH")chat.title=String(payload?.title);return chat;
  }
  if(resource==="tasks"){const message=findTask(a);if(!message)throw new ApiError("NOT_FOUND","Task not found.",404);const t=message.task;
    if(b==="requirements"){t.spec.requirements=payload?.requirements;t.row_version++;return t;}
    if(b==="run"){t.state="completed";t.result=makeResult(state,message.body,t.spec.requirements,state.prefs.output_language,t.spec.word_limit);return t;}
    if(b==="result"&&t.result){if(c==="finalize")t.result.review_state="final";else if(method==="PATCH"){t.result.markdown=String(payload?.markdown);t.result.result_revision_id=id();t.result.review_state="draft";}return t.result;}
  }
  if(resource==="exports"){const result=state.chats.flatMap(c=>c.messages).map(m=>m.task.result).find(r=>r?.result_revision_id===payload?.result_revision_id);return {download_url:demoSourceUrl(result?.markdown||"Sample answer")};}
  if(resource==="knowledge"){if(a==="calculations"){const inputs=(payload?.evidence_ids as string[]||[]).map(x=>state.evidence.find(e=>e.evidence_id===x));if(inputs.some(x=>!x||x.typed_data.value===undefined)||!inputs.length)fail("Choose valid numeric evidence IDs from Budget scenarios.csv.");const values=inputs.map(x=>Number(x!.typed_data.value));const value=payload?.operation==="ratio"?(values.length===2&&values[1]!==0?values[0]/values[1]:NaN):payload?.operation==="count_distinct"?new Set(values).size:values.reduce((s,v)=>s+v,0);if(!Number.isFinite(value))fail("Invalid ratio.");return {value:String(value),unit:payload?.unit,scope:payload?.scope,input_count:values.length,inputs};}if(a)return {markdown:"# Sample knowledge summary\n\n"+state.evidence.slice(0,5).map(e=>e.excerpt).join("\n\n")};return {snapshot_id:state.snapshot,facts:state.facts,masters:["product","validation","business","technology"].map(x=>({master_id:x,category_id:x,build_status:"ready"}))};}
  if(resource==="changes"){
    if(!a){if(method==="POST"){const values=payload?.values||{};const doc=state.documents.find(x=>x.document_id===values.document_id);state.changes.unshift({change_set_id:id(),base_snapshot_id:state.snapshot,status:"pending",plan_version:1,created_at:now(),applied_snapshot_id:null,items:[{item_id:id(),entity:payload?.operation==="edit_fact"?"fact":"source",decision:"pending",row_version:1,applied:0,before:doc?{...doc}:{},after:{...values,operation:payload?.operation}}]});return {};}return page(state.changes.filter(x=>x.status===(url.searchParams.get("status")==="applied"?"applied":"pending")));}
    const change=state.changes.find(x=>x.change_set_id===a);if(!change)throw new ApiError("NOT_FOUND","Proposal not found.",404);
    if(b==="items"){const item=change.items.find(x=>x.item_id===c);if(!item)throw new ApiError("NOT_FOUND","Item not found.",404);if(d==="diff")return {lines:["- Previous sample revision","+ Proposed sample revision"],truncated:false};item.decision=payload?.decision==="edit"?"approve":payload?.decision;if(payload?.edit)item.after={...item.after,...payload.edit};item.row_version++;}
    if(b==="approve-selection")change.items.filter(x=>x.after.parse_status==="parsed").forEach(x=>x.decision="approve");
    if(b==="rebase")change.base_snapshot_id=state.snapshot;
    if(b==="apply"){const items=change.items.filter(x=>payload?.selected_ids?.includes(x.item_id)&&x.decision==="approve");for(const item of items){item.applied=1;if(item.entity==="fact"){const fact={...item.after,fact_revision_id:id()} as unknown as Fact;state.facts=state.facts.filter(f=>f.fact_key!==fact.fact_key);state.facts.push(fact);}else {const doc=state.documents.find(x=>x.document_id===item.after.document_id);if(doc){doc.status=item.after.operation==="archive"?"archived":"current";if(item.after.name)doc.display_name=String(item.after.name);if(item.after.distribution)doc.distribution=String(item.after.distribution);}}}state.snapshot="demo-"+id().slice(0,8);change.applied_snapshot_id=state.snapshot;change.status="applied";for(const x of state.changes.filter(x=>x.status==="pending"))x.base_snapshot_id=state.snapshot;}
    return change;
  }
  if(resource==="intake"){if(method==="POST")return {receipt:"demo-organized"};return {plan_token:"demo-inbox",items:[{input_path:"sample-field-notes.txt",destination:"02-validation/sample-field-notes.txt",action:"organize"}]};}
  if(resource==="scans"){if(method==="POST"){const j=job("demo_scan");const scan:Scan={scan_id:id(),job_id:j.job_id,state:"completed",items:[{scan_item_id:id(),relative_path:"02-validation/sample-field-notes.txt",state:"new",size:540}]};state.scans.push(scan);return scan;}return state.scans.find(x=>x.scan_id===a);}
  if(resource==="imports"){if(method==="POST"&&data instanceof FormData){const j=job("demo_import");const files=data.getAll("files").filter(x=>x instanceof File) as File[];const manifest=JSON.parse(String(data.get("manifest")||"{}"));const rows=files.length?files.map((f,i)=>({name:f.name,folder:manifest.files?.[i]?.folder_id||"root"})):[{name:"sample-field-notes.txt",folder:"02-validation"}];const batch:Batch={batch_id:id(),job_id:j.job_id,state:"completed",items:[]};for(const row of rows){const folder=state.folders.find(x=>x.folder_id===row.folder);const relative=[folder?.relative_path,row.name].filter(Boolean).join("/");const doc:DocumentDetails={document_id:id(),display_name:nameOf(row.name),relative_path:relative,status:"pending",format:row.name.split(".").at(-1)||"txt",distribution:"normal",observed_at:now(),folder_id:row.folder,revisions:[{document_revision_id:id(),parse_run_id:id(),original_path:relative,status:"parsed",coverage:{units:1,parsed:1},samples:[],warnings:[]}]};const ev=makeEvidence(doc,"Sample import placeholder. Uploaded file contents are not parsed by the browser demo.",1);doc.revisions[0].samples=[ev];state.documents.push(doc);state.evidence.push(ev);const ch:Change={change_set_id:id(),base_snapshot_id:state.snapshot,status:"pending",plan_version:1,created_at:now(),applied_snapshot_id:null,items:[{item_id:id(),entity:"source",decision:"pending",row_version:1,applied:0,before:{},after:{document_id:doc.document_id,relative_path:relative,parse_status:"parsed",parse_run_id:doc.revisions[0].parse_run_id}}]};state.changes.unshift(ch);batch.items.push({item_id:id(),relative_path:relative,state:"pending",change_set_id:ch.change_set_id});}state.batches.push(batch);return batch;}return state.batches.find(x=>x.batch_id===a);}
  if(resource==="jobs"){if(!a)return page(state.jobs);const j=state.jobs.find(x=>x.job_id===a);if(!j)throw new ApiError("NOT_FOUND","Job not found.",404);if(b==="cancel")j.state="stopped";if(b==="retry")j.state="completed";return j;}
  if(resource==="backups"){if(method==="POST"){const j=job("demo_backup");const backup:Backup={backup_id:id(),job_id:j.job_id,state:"completed",snapshot_id:state.snapshot,created_at:now()};state.backups.unshift(backup);return backup;}return page(state.backups);}
  if(resource==="maintenance"){return {job_id:job("demo_"+a).job_id};}
  throw new ApiError("DEMO_UNAVAILABLE","This operation requires the local RAAI service.",400);
}
export async function demoRequest<T>(path:string,method="GET",data?:object,signal?:AbortSignal):Promise<T>{if(signal?.aborted)throw signal.reason;const result=await handle(path,method,data);if(method!=="GET")save();return result as T;}
