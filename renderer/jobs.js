/* 独立页面：只消费 jobs_* 桥接 API，不改变现有语音、问答及快捷键。 */
(() => {
  'use strict';
  const root=document.getElementById('jobRoot');
  root.innerHTML=`
  <header class="jobs-head"><div><h2>岗位筛选</h2><p>筛选合适的机会，核对后再沟通。</p></div>
    <div class="jobs-mode" role="group" aria-label="目标模式"><button data-job-mode="recruitment" aria-pressed="true">招聘平台</button><button data-job-mode="application" aria-pressed="false">网申表单</button></div></header>
  <div class="jobs-layout"><div>
    <section class="jobs-panel"><h3>筛选条件 <span class="jobs-hint">／ BOSS 直聘</span></h3>
      <fieldset id="jobsConfig" style="border:0;padding:0;margin:0;min-width:0"><div class="jobs-fields">
        <div class="jobs-field jobs-wide"><label for="jobsIndustries">公司行业 · 多选</label><input id="jobsIndustries" placeholder="不限，或输入行业，用逗号分隔"><div class="jobs-tags" id="jobsIndustryTags"><button type="button" data-tag="互联网">互联网</button><button type="button" data-tag="人工智能">人工智能</button><button type="button" data-tag="计算机软件">计算机软件</button><button type="button" data-tag="电子商务">电子商务</button></div></div>
        <div class="jobs-field"><label for="jobsKeywords">岗位关键词 · 任一匹配</label><input id="jobsKeywords" placeholder="例如：Java，视觉算法"></div>
        <div class="jobs-field"><label for="jobsCity">工作城市</label><input id="jobsCity" placeholder="不限，例如：上海"></div>
        <div class="jobs-field"><span>工作经验 / 年</span><div class="jobs-range"><input type="number" id="jobsExpMin" aria-label="经验下限" min="0" placeholder="不限"><span>—</span><input type="number" id="jobsExpMax" aria-label="经验上限" min="0" placeholder="不限"></div></div>
        <div class="jobs-field"><span>月薪要求 / K</span><div class="jobs-range"><input type="number" id="jobsSalaryMin" aria-label="月薪下限K" min="0" placeholder="不限"><span>—</span><input type="number" id="jobsSalaryMax" aria-label="月薪上限K" min="0" placeholder="不限"></div></div>
        <div class="jobs-field"><span>公司规模 / 人</span><div class="jobs-range"><input type="number" id="jobsSizeMin" aria-label="人数下限" min="0" placeholder="不限"><span>—</span><input type="number" id="jobsSizeMax" aria-label="人数上限" min="0" placeholder="不限"></div></div>
        <div class="jobs-field"><label for="jobsLimit">本轮最多扫描</label><input id="jobsLimit" type="number" min="1" max="100" value="20"></div>
      </div><label class="jobs-check"><input type="checkbox" id="jobsActive" checked>只处理“刚刚活跃 / 今日活跃 / 在线”的招聘者</label>
      <label class="jobs-check"><input type="checkbox" id="jobsAutoFilter" checked>自动点选网页筛选器</label>
      <p class="jobs-hint">范围有交集即匹配。行业多选按任一匹配；网页未显示的必要信息会跳过。若网页控件变动，可手动选好条件后关闭自动点选。</p>
      <div class="jobs-form-fields" id="jobsFormPane" hidden><div class="jobs-field"><label for="jobsForm">网申字段 JSON · 标签对应内容</label><textarea id="jobsForm" placeholder='{"姓名":"", "求职意向":""}'>{}</textarea></div><p class="jobs-hint">按网页字段标签填写普通文本；不覆盖已有内容。最终提交由你在网页完成。</p></div>
      </fieldset>
    </section>
    <section class="jobs-panel"><h3>沟通话术</h3><div class="jobs-fields">
      <div class="jobs-field"><label for="jobsYears">工作年限</label><input id="jobsYears" placeholder="按实际填写，如：3年"></div>
      <div class="jobs-field"><label for="jobsSkills">核心技术栈</label><input id="jobsSkills" placeholder="例如：Python、PyTorch、OpenCV"></div>
      <div class="jobs-field jobs-wide"><label for="jobsGreeting">打招呼模板</label><textarea id="jobsGreeting"></textarea><span class="jobs-hint">可用：{工作年限}、{核心技术栈}、{岗位名称}、{公司名称}</span></div>
      <div class="jobs-field"><label for="jobsSendMode">沟通方式</label><select id="jobsSendMode"><option value="confirm">逐条核对并确认</option><option value="interval">按间隔自动沟通与发送</option></select></div>
      <div class="jobs-field"><label for="jobsInterval">每次沟通 / 发送前等待（秒）</label><input id="jobsInterval" type="number" value="30" min="10" max="600"></div>
    </div><p id="jobsSendHint" class="jobs-hint">先核对岗位，再核对网页草稿。未确认不会点击沟通或发送。</p></section>
    <details class="jobs-panel jobs-advanced"><summary>浏览器连接与网申地址</summary><div class="jobs-fields">
      <div class="jobs-field jobs-wide"><label for="jobsUrl">目标页面完整地址</label><input id="jobsUrl" value="https://www.zhipin.com/web/geek/job"></div>
      <div class="jobs-field"><label for="jobsCdp">本地 CDP 地址</label><input id="jobsCdp" value="http://127.0.0.1:9222"></div>
      <div class="jobs-field"><label for="jobsPages">每个关键词最多翻页</label><input id="jobsPages" type="number" value="3" min="1" max="20"></div>
    </div><div class="jobs-actions"><button id="jobsBrowser">打开专用浏览器</button></div><p class="jobs-hint">首次在专用 Edge 中手动登录，后续复用登录态。普通浏览器若未开启 CDP，不能直接接管；此处不会复制登录凭据。遇到登录或验证码请人工完成。</p></details>
    <div class="jobs-actions"><button class="jobs-primary" id="jobsStart">启动筛选</button><button id="jobsSave">保存配置</button><button id="jobsDemo">本地演示</button></div><p class="jobs-note" id="jobsNote" role="status" aria-live="polite">配置仅保存在本机；演示不会访问招聘网站。</p>
  </div><aside class="jobs-aside">
    <section class="jobs-panel"><h3>执行进度</h3><div class="jobs-status" id="jobsState">尚未启动</div>
      <div class="jobs-stats"><div><b id="jobsScanned">0</b><span>已扫描</span></div><div><b id="jobsSkipped">0</b><span>已跳过</span></div><div><b id="jobsProcessed">0</b><span>已处理</span></div></div>
      <p class="jobs-hint" id="jobsCounts">草稿 0 · 已发送 0</p><div class="jobs-actions"><button id="jobsPause" disabled>暂停</button><button id="jobsStop" disabled>停止</button></div>
      <ol id="jobsLog" class="jobs-log" aria-label="执行记录"></ol>
    </section>
    <section class="jobs-panel"><h3>待核对的沟通</h3><p class="jobs-hint" id="jobsEmpty">符合条件的岗位和话术会显示在这里。</p>
      <div class="jobs-pending" id="jobsPending" hidden><b id="jobsJobTitle"></b><p id="jobsCompany" class="jobs-hint"></p><a id="jobsJobUrl" target="_blank" rel="noopener noreferrer">查看岗位</a><div class="jobs-preview" id="jobsDraft"></div><p class="jobs-hint" id="jobsPendingHint"></p><div class="jobs-actions"><button id="jobsApprove" class="jobs-primary">确认</button><button id="jobsSkip">跳过</button></div></div>
    </section>
  </aside></div>`;
  const $=id=>root.querySelector('#'+id);
  let config=null, mode='recruitment', status=null, loaded=false, busy=false;
  const words=value=>[...new Set(value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean))];
  const number=id=>$(id).value.trim()===''?null:Number($(id).value);
  const showNote=(text,error=false)=>{$('jobsNote').textContent=text;$('jobsNote').classList.toggle('error',error)};
  async function call(name,...args){
    if(!window.pywebview?.api?.[name])throw new Error('请在更新后的面试猴桌面程序中使用此功能');
    const result=await window.pywebview.api[name](...args);
    if(!result?.ok)throw new Error(result?.error||'操作失败');
    return result;
  }
  function selectMode(value){mode=value;root.querySelectorAll('[data-job-mode]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.jobMode===mode));$('jobsFormPane').hidden=mode!=='application'}
  function syncTags(){const selected=words($('jobsIndustries').value);root.querySelectorAll('[data-tag]').forEach(b=>b.setAttribute('aria-pressed',selected.includes(b.dataset.tag)))}
  function populate(c){
    config=c;selectMode(c.mode);
    const fields={jobsIndustries:c.industries.join('，'),jobsKeywords:c.keywords.join('，'),jobsCity:c.city,jobsExpMin:c.experience.min,jobsExpMax:c.experience.max,jobsSalaryMin:c.salary_k.min,jobsSalaryMax:c.salary_k.max,jobsSizeMin:c.company_size.min,jobsSizeMax:c.company_size.max,jobsLimit:c.max_jobs,jobsPages:c.max_pages,jobsGreeting:c.greeting,jobsYears:c.variables['工作年限']||'',jobsSkills:c.variables['核心技术栈']||'',jobsSendMode:c.send_mode,jobsInterval:c.interval_seconds,jobsUrl:c.target_url,jobsCdp:c.cdp_url,jobsForm:JSON.stringify(c.form_fields,null,2)};
    Object.entries(fields).forEach(([id,v])=>$(id).value=v??'');$('jobsActive').checked=c.active_only;$('jobsAutoFilter').checked=c.apply_filters;syncTags();sendHint();
  }
  function read(){
    if(!config)throw new Error('配置尚未加载，请确认桌面程序已更新');
    let form;try{form=JSON.parse($('jobsForm').value||'{}')}catch(e){throw new Error('网申字段须为有效 JSON 对象')}
    return {...config,mode,industries:words($('jobsIndustries').value),keywords:words($('jobsKeywords').value),city:$('jobsCity').value.trim(),experience:{min:number('jobsExpMin'),max:number('jobsExpMax')},salary_k:{min:number('jobsSalaryMin'),max:number('jobsSalaryMax')},company_size:{min:number('jobsSizeMin'),max:number('jobsSizeMax')},active_only:$('jobsActive').checked,apply_filters:$('jobsAutoFilter').checked,greeting:$('jobsGreeting').value,variables:{...config.variables,'工作年限':$('jobsYears').value,'核心技术栈':$('jobsSkills').value},send_mode:$('jobsSendMode').value,interval_seconds:number('jobsInterval'),max_jobs:number('jobsLimit'),max_pages:number('jobsPages'),cdp_url:$('jobsCdp').value.trim(),target_url:$('jobsUrl').value.trim(),form_fields:form};
  }
  async function load(){try{const r=await call('jobs_load');if(!loaded){populate(r.config);loaded=true}renderStatus(r.status)}catch(e){showNote(e.message,true)}}
  const names={idle:'尚未启动',connecting:'连接浏览器',filtering:'应用筛选',running:'正在处理',awaiting_confirmation:'等待你确认',countdown:'等待执行',completed:'本轮已完成',stopped:'已停止',error:'需要处理'};
  function renderStatus(s){
    status=s;const running=!['idle','completed','stopped','error'].includes(s.state);
    $('jobsState').textContent=(s.demo?'演示 · ':'')+(s.paused?'已暂停':names[s.state]||s.state);
    for(const [id,key] of [['jobsScanned','scanned'],['jobsSkipped','skipped'],['jobsProcessed','processed']])$(id).textContent=s[key];
    $('jobsCounts').textContent=`草稿 ${s.drafted} · 已发送 ${s.sent}`;
    $('jobsPause').disabled=!running;$('jobsPause').textContent=s.paused?'继续':'暂停';$('jobsStop').disabled=!running;
    ['jobsStart','jobsDemo','jobsSave','jobsBrowser'].forEach(id=>$(id).disabled=running);
    root.querySelectorAll('input,textarea,select,[data-tag],[data-job-mode]').forEach(el=>el.disabled=running);
    const pending=s.pending;$('jobsPending').hidden=!pending;$('jobsEmpty').hidden=!!pending;
    if(pending){$('jobsJobTitle').textContent=pending.job.title;$('jobsCompany').textContent=pending.job.company;$('jobsDraft').textContent=pending.text;
      const url=new URL(pending.job.url);$('jobsJobUrl').href=['https:','http:'].includes(url.protocol)?url.href:'#';
      $('jobsApprove').textContent=pending.stage==='open'?'确认打开沟通':'确认发送话术';$('jobsSkip').textContent=pending.stage==='open'?'跳过':'仅保留草稿';
      $('jobsPendingHint').textContent=pending.stage==='open'?'打开沟通可能触发平台默认招呼；请先确认这个岗位。':'点击确认后发送上方文本。若你在网页修改了草稿，程序会停止，请在网页自行发送。';
      $('jobsApprove').disabled=s.paused||s.state==='countdown';$('jobsSkip').disabled=s.paused||s.state==='countdown';
    }
    if(s.message){showNote(s.message,s.state==='error');const log=$('jobsLog');if(log.firstChild?.dataset.message!==s.message){const row=document.createElement('li');row.dataset.message=s.message;row.textContent=new Date().toLocaleTimeString()+' · '+s.message;log.prepend(row);while(log.childElementCount>80)log.lastChild.remove()}}
  }
  window.jobAutomationEvent=renderStatus;
  function sendHint(){$('jobsSendHint').textContent=$('jobsSendMode').value==='interval'?'启动后会按间隔自动打开沟通并发送话术；可随时暂停或停止。请先使用本地演示核对配置。':'先核对岗位，再核对网页草稿。未确认不会点击沟通或发送。'}
  async function action(fn){if(busy)return;busy=true;try{await fn()}catch(e){showNote(e.message,true)}finally{busy=false}}
  $('jobsSave').onclick=()=>action(async()=>{const r=await call('jobs_save',read());config=r.config;showNote('配置已保存到本机')});
  $('jobsBrowser').onclick=()=>action(async()=>{await call('jobs_save',read());const r=await call('jobs_open_browser');showNote(r.message)});
  $('jobsStart').onclick=()=>action(async()=>{const c=read();if(c.send_mode==='interval'&&!confirm('启动后将按间隔自动联系符合条件的招聘者并发送话术。确认使用当前配置？'))return;const r=await call('jobs_start',c,false);renderStatus(r.status)});
  $('jobsDemo').onclick=()=>action(async()=>{const c=read();c.mode='recruitment';c.target_url='https://www.zhipin.com/web/geek/job';c.keywords=[];c.industries=[];c.city='';c.experience={min:null,max:null};c.salary_k={min:null,max:null};c.company_size={min:null,max:null};c.active_only=true;c.variables={'工作年限':'3年（演示）','核心技术栈':'Python、OpenCV（演示）'};c.greeting='您好，我关注{岗位名称}，核心技术栈是{核心技术栈}。';c.send_mode='confirm';const r=await call('jobs_start',c,true);renderStatus(r.status)});
  $('jobsPause').onclick=()=>action(async()=>renderStatus((await call('jobs_control',status?.paused?'resume':'pause')).status));
  $('jobsStop').onclick=()=>action(async()=>renderStatus((await call('jobs_control','stop')).status));
  $('jobsApprove').onclick=()=>action(async()=>{await call('jobs_control','approve',status.pending.token);$('jobsApprove').disabled=true;$('jobsSkip').disabled=true});
  $('jobsSkip').onclick=()=>action(async()=>{await call('jobs_control','skip',status.pending.token);$('jobsApprove').disabled=true;$('jobsSkip').disabled=true});
  root.querySelectorAll('[data-job-mode]').forEach(b=>b.onclick=()=>selectMode(b.dataset.jobMode));
  root.querySelectorAll('[data-tag]').forEach(b=>b.onclick=()=>{const tags=words($('jobsIndustries').value);const index=tags.indexOf(b.dataset.tag);if(index<0)tags.push(b.dataset.tag);else tags.splice(index,1);$('jobsIndustries').value=tags.join('，');syncTags()});
  $('jobsIndustries').addEventListener('input',syncTags);$('jobsSendMode').onchange=sendHint;
  document.querySelector('[data-nav="jobs"]').addEventListener('click',load);
  window.addEventListener('pywebviewready',load);if(window.pywebview?.api)load();
})();
