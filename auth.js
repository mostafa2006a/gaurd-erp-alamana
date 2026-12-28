/* مؤسسة الأمانة — الدخول وإدارة المستخدمين عبر الخادم (server.py)
   التحقق من كلمة المرور والصلاحيات يتم على الخادم، والمتصفح يحمل كوكي جلسة HttpOnly فقط. */
const Auth=(()=>{
  const IDLE_MS=15*60*1000;
  const ROLES={admin:'مدير',accountant:'محاسب',viewer:'مشاهدة'};
  const PERMS={admin:['write','backup','restore','users'],accountant:['write','backup'],viewer:[]};
  let me=null,users=[],cb={login:async()=>{},logout:()=>{}},idleTimer=null,lastAct=Date.now(),lastPing=0;
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  async function api(method,path,body){
    const opts={method,credentials:'same-origin',headers:{'X-Requested-With':'amanah'}};
    if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body)}
    let res;try{res=await fetch(path,opts)}catch(e){return {status:0,data:{error:'تعذر الاتصال بالخادم'}}}
    let data={};try{data=await res.json()}catch(e){}
    if(res.status===401&&me&&path!=='/api/login')expired();
    return {status:res.status,data};
  }
  const current=()=>me?{...me}:null;
  const can=p=>Boolean(me&&(PERMS[me.role]||[]).includes(p));
  /* v9: هل الصفحة مسموحة لهذا المستخدم؟ (المدير والمستخدم بلا قيود: كل الصفحات) */
  const canPage=p=>{if(!me||me.role==='admin')return true;const s=me.scope;return !(s&&Array.isArray(s.pages)&&s.pages.length)||s.pages.includes(p)};
  const fail=r=>({ok:false,msg:(r.data&&r.data.error)||'تعذر تنفيذ العملية'});

  function expired(){if(!me)return;me=null;users=[];clearInterval(idleTimer);cb.logout();showOverlay('login','انتهت الجلسة. سجّل الدخول من جديد.')}
  async function startSession(u,resumed){me=u;lastAct=Date.now();hideOverlay();watchIdle();await cb.login(u,{resumed:Boolean(resumed)})}
  function watchIdle(){clearInterval(idleTimer);idleTimer=setInterval(()=>{if(me&&Date.now()-lastAct>IDLE_MS)logout('انتهت الجلسة لعدم النشاط. سجّل الدخول من جديد.')},15000)}
  async function logout(msg){clearInterval(idleTimer);const had=me;me=null;users=[];if(had)await api('POST','/api/logout',{});cb.logout();showOverlay('login',msg)}

  /* v10: الدخول على خطوتين. النتيجة: {next} = يلزم رمز التحقق، أو {user, recovery} = تم الدخول */
  const step=r=>r.status!==200?{...fail(r),mfa:r.data&&r.data.mfa}:r.data.mfa?{ok:true,next:r.data}:{ok:true,user:r.data.user,recovery:r.data.recovery};
  async function setup(name,username,password){return step(await api('POST','/api/setup',{name,username,password}))}
  async function login(username,password,code){return step(await api('POST','/api/login',{username,password,code}))}
  /* تغيير الهاتف: يحتاج كلمة المرور ورمزًا حاليًا، ثم يعيد التفعيل عند الدخول */
  async function resetMfa(password,code){
    const r=await api('POST','/api/mfa/reset',{password,code});if(r.status!==200)return fail(r);
    me=null;users=[];clearInterval(idleTimer);cb.logout();showOverlay('login','تم. سجّل الدخول الآن لربط الهاتف الجديد.');return {ok:true}
  }

  /* ---- المستخدمون (للمدير) ---- */
  async function refreshUsers(){const r=await api('GET','/api/users');users=r.status===200?r.data.users:[];return users}
  const list=()=>users.slice();
  async function addUser(u){const r=await api('POST','/api/users',u);return r.status===200?{ok:true}:fail(r)}
  async function updateUser(id,p){const r=await api('PATCH','/api/users/'+encodeURIComponent(id),p);return r.status===200?{ok:true}:fail(r)}
  async function deleteUser(id){const r=await api('DELETE','/api/users/'+encodeURIComponent(id),undefined);return r.status===200?{ok:true}:fail(r)}
  async function changeOwnPassword(oldPw,newPw){const r=await api('POST','/api/password',{old:oldPw,new:newPw});return r.status===200?{ok:true}:fail(r)}

  /* ---- واجهة الدخول ---- */
  function overlay(){let el=document.getElementById('authOverlay');if(!el){el=document.createElement('div');el.id='authOverlay';el.className='auth-overlay';document.body.appendChild(el)}return el}
  function hideOverlay(){const el=document.getElementById('authOverlay');if(el)el.remove();document.body.classList.remove('locked')}
  function showOverlay(mode,msg){
    document.body.classList.add('locked');const el=overlay();const setupMode=mode==='setup';
    el.innerHTML=`<button type="button" class="icon-btn auth-theme" data-theme-toggle aria-label="تبديل الوضع الليلي">☾</button><div class="auth-card"><div class="auth-brand"><img class="auth-logo" src="${typeof LOGO_DATA!=='undefined'?LOGO_DATA:'logo.png'}" alt="الأمانة"><div><div class="auth-title">مؤسسة الأمانة</div><div class="auth-sub">${setupMode?'إنشاء حساب المدير (أول تشغيل)':'تسجيل الدخول'}</div></div></div>
    ${msg?`<div class="auth-msg ${setupMode?'':'info'}">${esc(msg)}</div>`:''}
    <form id="authForm" autocomplete="on" novalidate>
      ${setupMode?'<label>الاسم</label><input id="aName" autocomplete="name" />':''}
      <label>اسم المستخدم</label><input id="aUser" autocomplete="username" dir="ltr" autocapitalize="off" />
      <label>كلمة المرور</label><input id="aPass" type="password" autocomplete="${setupMode?'new-password':'current-password'}" dir="ltr" />
      ${setupMode?'<label>تأكيد كلمة المرور</label><input id="aPass2" type="password" autocomplete="new-password" dir="ltr" />':''}
      <label class="auth-check"><input id="aShow" type="checkbox" /> إظهار كلمة المرور</label>
      <div id="authErr" class="auth-msg err" style="display:none"></div>
      <button class="btn primary auth-btn" id="aSubmit" type="submit">${setupMode?'إنشاء الحساب والدخول':'دخول'}</button>
    </form>
    <div class="auth-foot">${setupMode?'هذا الحساب هو المدير ويمكنه إضافة بقية المستخدمين لاحقًا.':'البيانات محفوظة على خادم المكتب.'}</div></div>`;
    if(window.Theme)Theme.paint();
    const err=m=>{const e=el.querySelector('#authErr');e.textContent=m;e.style.display=m?'block':'none'};
    el.querySelector('#aShow').addEventListener('change',e=>{el.querySelectorAll('input[data-pw]').forEach(i=>{i.type=e.target.checked?'text':'password'})});
    el.querySelectorAll('input[type=password]').forEach(i=>{i.dataset.pw='1'});
    el.querySelector('#authForm').addEventListener('submit',async ev=>{
      ev.preventDefault();err('');const btn=el.querySelector('#aSubmit');btn.disabled=true;
      const user=el.querySelector('#aUser').value,pass=el.querySelector('#aPass').value;
      try{
        if(setupMode&&pass!==el.querySelector('#aPass2').value){err('تأكيد كلمة المرور غير مطابق');return}
        const r=setupMode?await setup(el.querySelector('#aName').value,user,pass):await login(user,pass);
        if(r.ok)return await advance(r,user,pass);
        err(r.msg);const p=el.querySelector('#aPass');if(p){p.value='';p.focus()}
      }finally{btn.disabled=false}
    });
    setTimeout(()=>{const f=el.querySelector(setupMode?'#aName':'#aUser');f&&f.focus()},0);
  }

  /* ---- v10: التحقق بخطوتين ---- */
  const card=(title,sub,body)=>`<button type="button" class="icon-btn auth-theme" data-theme-toggle aria-label="تبديل الوضع الليلي">☾</button><div class="auth-card"><div class="auth-brand"><img class="auth-logo small" src="${typeof LOGO_DATA!=='undefined'?LOGO_DATA:'logo.png'}" alt="الأمانة"><div><div class="auth-title">${title}</div><div class="auth-sub">${sub}</div></div></div>${body}</div>`;
  function advance(r,user,pass){
    if(r.next)return showCode(r.next,user,pass);
    if(r.recovery)return showRecovery(r.recovery,r.user);
    return startSession(r.user)
  }
  function showCode(next,user,pass){
    document.body.classList.add('locked');const el=overlay(),first=next.mfa==='setup';
    el.innerHTML=card(first?'ربط هاتفك بالحساب':'رمز التحقق',first?'حساب المدير يحتاج رمزًا من هاتفك مع كلمة المرور. الربط مرة واحدة فقط.':'اكتب الرمز الظاهر في تطبيق التحقق على هاتفك',
    `${first?`<ol class="auth-steps"><li>ثبّت على هاتفك <b>Google Authenticator</b> أو <b>Microsoft Authenticator</b>.</li>
      <li>من التطبيق اضغط + ثم امسح هذا الرمز:<div class="auth-qr">${typeof QR!=='undefined'?QR.svg(next.uri):''}</div>
      <div class="auth-alt">تستخدم الهاتف نفسه؟ <a href="${esc(next.uri)}">افتح تطبيق التحقق</a>، أو أضف هذا المفتاح يدويًا:</div>
      <div class="auth-key"><code dir="ltr">${esc(next.secret.replace(/(.{4})(?=.)/g,'$1 '))}</code><button type="button" class="btn small ghost" id="mCopy">نسخ</button></div></li>
      <li>اكتب الرمز المكوّن من 6 أرقام الذي يظهر في التطبيق:</li></ol>`:''}
    <form id="mfaForm" autocomplete="off" novalidate><label for="mCode"${first?' class="sr-only"':''}>الرمز</label>
      <input id="mCode" class="auth-code" inputmode="${first?'numeric':'text'}" autocomplete="one-time-code" maxlength="14" dir="ltr" autocapitalize="off" spellcheck="false" />
      <div id="authErr" class="auth-msg err" role="alert" style="display:none"></div>
      <button class="btn primary auth-btn" id="mSubmit" type="submit">${first?'تفعيل ودخول':'دخول'}</button>
      <button class="btn ghost auth-btn" id="mBack" type="button">رجوع</button></form>
    <div class="auth-foot">${first?'لو ضاع الهاتف ستدخل برموز الاسترداد التي تظهر في الخطوة التالية.':'ضاع الهاتف؟ اكتب أحد رموز الاسترداد بدل الرمز.'}</div>`);
    if(window.Theme)Theme.paint();
    const inp=el.querySelector('#mCode'),err=m=>{const e=el.querySelector('#authErr');e.textContent=m;e.style.display=m?'block':'none'};
    if(first)el.querySelector('#mCopy').addEventListener('click',e=>copyText(next.secret,e.target));
    el.querySelector('#mBack').addEventListener('click',()=>showOverlay('login'));
    el.querySelector('#mfaForm').addEventListener('submit',async ev=>{
      ev.preventDefault();err('');const code=inp.value.trim();if(!code){err('اكتب الرمز أولًا');inp.focus();return}
      const btn=el.querySelector('#mSubmit');btn.disabled=true;
      try{
        const r=await login(user,pass,code);
        if(r.ok)return await advance(r,user,pass);
        err(r.msg);inp.value='';inp.focus()
      }finally{btn.disabled=false}
    });
    if(first)el.scrollTop=0;else setTimeout(()=>inp.focus(),0);  // في الربط يقرأ الخطوات أولًا
  }
  /* تظهر مرة واحدة بعد التفعيل، ولا يكمل المستخدم قبل تأكيد حفظها */
  function showRecovery(codes,user){
    document.body.classList.add('locked');const el=overlay(),text=['مؤسسة الأمانة — رموز استرداد حساب '+user.username,...codes,'كل رمز يعمل مرة واحدة فقط. احفظها بعيدًا عن الهاتف.'].join('\r\n');
    el.innerHTML=card('احفظ رموز الاسترداد','لو ضاع هاتفك، كل رمز منها يدخلك مرة واحدة. لن تظهر مرة أخرى.',
    `<ul class="auth-codes" dir="ltr">${codes.map(c=>`<li><code>${esc(c)}</code></li>`).join('')}</ul>
    <div class="btn-group" style="justify-content:center"><button type="button" class="btn ghost" id="rCopy">نسخ</button><button type="button" class="btn ghost" id="rSave">تنزيل ملف</button></div>
    <label class="auth-check"><input id="rOk" type="checkbox" /> حفظت الرموز في مكان آمن</label>
    <button class="btn primary auth-btn" id="rGo" type="button" disabled>متابعة</button>`);
    if(window.Theme)Theme.paint();
    el.querySelector('#rCopy').addEventListener('click',e=>copyText(codes.join('\n'),e.target));
    el.querySelector('#rSave').addEventListener('click',()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\uFEFF'+text],{type:'text/plain;charset=utf-8'}));a.download='رموز_استرداد_الأمانة.txt';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1500)});
    el.querySelector('#rOk').addEventListener('change',e=>{el.querySelector('#rGo').disabled=!e.target.checked});
    el.querySelector('#rGo').addEventListener('click',()=>startSession(user));
  }
  async function copyText(t,btn){
    let ok=false;try{await navigator.clipboard.writeText(t);ok=true}catch(e){  // على http داخل المكتب لا تتوفر الحافظة الحديثة
      const a=document.createElement('textarea');a.value=t;a.style.cssText='position:fixed;opacity:0';document.body.appendChild(a);a.select();try{ok=document.execCommand('copy')}catch(_){}a.remove()}
    const was=btn.textContent;btn.textContent=ok?'تم النسخ ✓':'انسخه يدويًا';setTimeout(()=>{btn.textContent=was},1600)
  }

  async function init(callbacks){
    cb={...cb,...callbacks};
    ['click','keydown','touchstart','mousemove'].forEach(ev=>document.addEventListener(ev,()=>{
      lastAct=Date.now();if(me&&lastAct-lastPing>60000){lastPing=lastAct;api('POST','/api/ping',{})}
    },{passive:true}));
    const r=await api('GET','/api/status');
    if(r.status===0){showOverlay('login','تعذر الاتصال بالخادم. تأكد أن server.py يعمل ثم أعد تحميل الصفحة.');return}
    if(r.data.user)await startSession(r.data.user,true);
    else showOverlay(r.data.setup?'setup':'login');
  }
  return {init,login,logout,current,can,canPage,list,refreshUsers,addUser,updateUser,deleteUser,changeOwnPassword,setup,resetMfa,api,ROLES};
})();
