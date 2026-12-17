'use strict';
const $ = (id) => document.getElementById(id);
let session = { admin: false };
let status = { state: 'connecting' };
let pending = false;
let messages = [];
let adminModels = [];
let memoryEpoch = 0;
const dialog = $('admin-dialog');
const size = (bytes) => `${(bytes / 1048576).toFixed(1)} MiB`;

async function api(path, body) {
  const options = { credentials: 'same-origin', headers: {} };
  if (body !== undefined) {
    options.method = 'POST';
    options.body = JSON.stringify(body);
    options.headers['Content-Type'] = 'application/json';
    if (session.csrf) options.headers['X-CSRF-Token'] = session.csrf;
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || 'The request failed. Please retry.');
    error.status = response.status;
    error.retry = response.headers.get('Retry-After');
    throw error;
  }
  return data;
}

function paintStatus() {
  const labels = {loaded:'Loaded',unloaded:'Unloaded',loading:'Loading',unloading:'Unloading',error:'Load failed',connecting:'Connecting',offline:'Disconnected'};
  const label = labels[status.state] || 'Unavailable';
  $('model-state').textContent = label;
  for (const node of document.querySelectorAll('.engine-card strong')) node.textContent = status.model || 'Model B';
  $('model-choice').value = (status.model || 'Model B').replace('Model ', '');
  $('state-dot').className = `state-dot ${status.state}`;
  $('admin-state').textContent = status.error || label;
  const measured = value => status.state !== 'offline' && Number.isFinite(value);
  const memorySize = value => measured(value) ? size(value) : '—';
  $('memory-total').textContent = memorySize(status.total_bytes);
  const free = status.state === 'offline' ? undefined : status.system_free_percent;
  $('memory-free').textContent = Number.isFinite(free) ? `(Free: ${free.toFixed(1)}%)` : '(Free: —)';
  $('memory-free').className = 'memory-free' + (Number.isFinite(free) ? (free < 5 ? ' red' : free < 25 ? ' yellow' : ' green') : '');
  paintAdminModels();
  $('memory-app').textContent = memorySize(status.app_bytes);
  $('memory-model').textContent = memorySize(status.model_bytes);
  $('memory-disk').textContent = memorySize(status.model_file_bytes);
  $('memory-surreal').textContent = memorySize(status.surrealdb_bytes)
    + (measured(status.surrealdb_bytes) && status.surrealdb_state === 'stopped' ? ' (stopped)' : '');
  $('memory-system').textContent = measured(status.system_used_bytes) && measured(status.system_total_bytes)
    ? `${(status.system_used_bytes / 1073741824).toFixed(2)} / ${(status.system_total_bytes / 1073741824).toFixed(2)} GiB` : '—';
  $('memory-available').textContent = memorySize(status.system_available_bytes);
  $('load-model').disabled = ['loaded','loading','unloading'].includes(status.state);
  $('unload-model').disabled = ['unloaded','unloading','offline','connecting'].includes(status.state);
  const available = status.state === 'loaded';
  $('send').disabled = pending || !available;
  $('message').disabled = pending;
  $('message').placeholder = 'Write a question';
  $('composer-hint').textContent = pending ? 'Thinking…' : 'Enter to send · Shift + Enter for a new line';
}

function paintAdminModels() {
  const selected = session.admin && adminModels.find(item => `Model ${item.id}` === status.model);
  $('model-capability').textContent = selected ? selected.capability || '' : '';
  for (const option of $('model-choice').options) {
    const item = session.admin && adminModels.find(model => model.id === option.value);
    const speed = item?.speed ? `≈${item.speed.avg_seconds.toFixed(2)} s` : 'Not measured';
    option.textContent = item ? `Model ${item.id} · ${speed} — ${item.name}` : `Model ${option.value}`;
  }
}

async function refreshAdminModels() {
  const result = session.admin ? await api('/api/model/catalog') : {models: []};
  adminModels = session.admin ? result.models : [];
  if (session.admin) {
    $('model-choice').replaceChildren(...adminModels.map(item => {const option = document.createElement('option'); option.value = item.id; return option;}));
    $('model-choice').value = (status.model || 'Model B').replace('Model ', '');
  }
  paintAdminModels();
}

function paintSession() {
  $('model-controls').disabled = !session.admin;
  $('open-admin').hidden = session.admin;
  $('login-panel').hidden = session.admin;
  $('controls-panel').hidden = !session.admin;
  $('admin-label').textContent = session.admin ? 'Model controls' : 'Admin sign in';
  $('mobile-admin').textContent = session.admin ? 'Controls' : 'Admin';
  if (!session.admin) {
    adminModels = [];
    memoryEpoch++;
    $('memory-text').value = '';
    $('memory-query').value = '';
    $('memory-notice').textContent = '';
    $('memory-results').replaceChildren();
    $('hf-repo').replaceChildren();
    $('hf-file').replaceChildren();
    $('hf-query').value = '';
    $('hf-progress').textContent = '';
    $('hf-download').disabled = true;
  }
  paintAdminModels();
}

async function refreshStatus() {
  try { status = await api('/api/status'); }
  catch { status = {...status,state:'offline'}; }
  paintStatus();
}

function notice(message, error = false) {
  $('admin-notice').textContent = message;
  $('admin-notice').className = `admin-notice${error ? ' error' : ''}`;
}

async function openAdmin() {
  if (!dialog.open) dialog.showModal();
  try { session = await api('/api/auth/session'); paintSession(); await refreshAdminModels(); if(session.admin && !hfPolling){hfPolling=true;pollDownload();} }
  catch { notice('Could not check the admin session. Please retry.', true); }
  refreshStatus();
}
$('open-admin').addEventListener('click', openAdmin);
$('model-controls').addEventListener('click', openAdmin);
$('mobile-admin').addEventListener('click', openAdmin);
$('close-admin').addEventListener('click', () => dialog.close());
dialog.addEventListener('click', (event) => { if (event.target === dialog && event.offsetX < 0) dialog.close(); });

function toggleMetrics() {
  $('memory-details').hidden = !$('memory-details').hidden;
  $('metrics-toggle').setAttribute('aria-expanded', String(!$('memory-details').hidden));
}
$('metrics-toggle').addEventListener('click', toggleMetrics);
document.querySelector('.live-metrics').addEventListener('click', (event) => {
  if (matchMedia('(max-width:760px)').matches && !event.target.closest('.metric-popover')) toggleMetrics();
});

$('request-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('request-code').disabled = true;
  notice('Sending your code…');
  try {
    await api('/api/auth/request-code', {email:$('admin-email').value});
    $('request-form').hidden = true;
    $('verify-form').hidden = false;
    $('otp').focus();
    notice('SenderMesh accepted your code for delivery. Check your inbox.');
  } catch (error) { notice(error.message + (error.retry ? ` Retry in ${error.retry} seconds.` : ''), true); }
  finally { $('request-code').disabled = false; }
});
$('resend-code').addEventListener('click', () => {
  $('verify-form').hidden = true;
  $('request-form').hidden = false;
  $('otp').value = '';
  notice('You can request one code per minute.');
});
$('verify-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.target.querySelector('button');
  button.disabled = true;
  try {
    session = await api('/api/auth/verify', {code:$('otp').value.trim()});
    $('otp').value = '';
    paintSession();
    await refreshAdminModels();
    notice('You’re signed in. You can now manage the model.');
  } catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
});
for (const action of ['load','unload']) {
  $(`${action}-model`).addEventListener('click', async () => {
    $(`${action}-model`).disabled = true;
    notice(action === 'load' ? 'Starting the model…' : 'Releasing the model memory…');
    try {
      status = await api(`/api/model/${action}`, {});
      paintStatus();
      notice(action === 'load' ? 'The model is starting. Its status updates above.' : 'Model unloaded. Its process memory has been released.');
    } catch (error) {
      notice(error.message, true);
      if (error.status === 401) {session={admin:false};paintSession();}
      await refreshStatus();
    }
  });
}
$('logout').addEventListener('click', async () => {
  try {
    await api('/api/auth/logout', {});
    session = {admin:false};
    paintSession();
    $('request-form').hidden = false;
    $('verify-form').hidden = true;
    notice('Signed out. The current model state is unchanged.');
  } catch (error) {notice(error.message,true);}
});

function showMessage(message, document) {
  const article = window.document.createElement('article');
  article.className = `message ${message.role}`;
  const author = window.document.createElement('div');
  author.className = 'message-author';
  const avatar = window.document.createElement('span');
  avatar.className = 'message-avatar';
  avatar.textContent = message.role === 'user' ? 'Y' : 'e';
  author.append(avatar, window.document.createTextNode(message.role === 'user' ? 'You' : status.model || 'Assistant'));
  const body = window.document.createElement('div');
  body.className = 'message-body';
  for (const text of document ? document.paragraphs : [message.content]) {
    const paragraph = window.document.createElement('p');
    paragraph.textContent = text;
    body.append(paragraph);
  }
  article.append(author, body);
  if (document) {
    const details = window.document.createElement('details');
    details.className = 'json-details';
    details.open = Boolean(document.encoding);
    const summary = window.document.createElement('summary');
    summary.textContent = 'View JSON';
    const pre = window.document.createElement('pre');
    pre.textContent = JSON.stringify(document, null, 2);
    details.append(summary,pre);
    article.append(details);
  }
  $('messages').append(article);
  $('welcome').hidden = true;
  $('chat-scroll').scrollTop = $('chat-scroll').scrollHeight;
}

$('chat-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const content = $('message').value.trim();
  if (!content || pending || status.state !== 'loaded') return;
  pending = true;
  $('chat-error').hidden = true;
  const user = {role:'user',content};
  let context = [...messages.slice(-6), user];
  while (context.reduce((total,item)=>total+item.content.length,0)>4500 && context.length>1) context=context.slice(2);
  showMessage(user);
  $('message').value = '';
  $('conversation-name').textContent = messages.length ? $('conversation-name').textContent : content;
  paintStatus();
  try {
    const document = await api('/api/chat', {messages:context});
    const assistant = {role:'assistant',content:document.paragraphs.join('\n\n')};
    messages.push(user,assistant);
    showMessage(assistant,document);
  } catch (error) {
    $('chat-error').textContent = error.message;
    $('chat-error').hidden = false;
    $('message').value = content;
    // Failed turns do not become assistant context or duplicated user messages.
    $('messages').lastElementChild?.remove();
    if (!messages.length) $('welcome').hidden = false;
  } finally {
    pending = false;
    await refreshStatus();
    if (session.admin) {
      try { await refreshAdminModels(); } catch {}
    }
    $('message').focus();
  }
});
$('message').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!$('send').disabled) $('chat-form').requestSubmit();
  }
});
function newChat() {
  if (pending) return;
  messages=[];
  $('messages').replaceChildren();
  $('welcome').hidden=false;
  $('chat-error').hidden=true;
  $('conversation-name').textContent='A fresh conversation';
  $('message').value='';
  $('message').focus();
}
$('new-chat').addEventListener('click', newChat);
$('mobile-new-chat').addEventListener('click', newChat);
for (const suggestion of document.querySelectorAll('[data-prompt]')) {
  suggestion.addEventListener('click', () => {$('message').value=suggestion.dataset.prompt;$('message').focus();});
}
refreshStatus();
api('/api/auth/session').then((data)=>{session=data;paintSession();refreshAdminModels().catch(()=>{});}).catch(()=>{});
setInterval(()=>{if(!document.hidden)refreshStatus();},3000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshStatus();});

$('model-choice').addEventListener('change',async(event)=>{try{status=await api('/api/model/select',{model:event.target.value});paintStatus();notice('Model selected. Load it when ready.');}catch(error){notice(error.message,true);paintStatus();}});

let hfPolling = false;
function hfOptions(id,items,label,value) {
  $(id).replaceChildren(...items.map(item=>{const option=document.createElement('option');option.textContent=label(item);option.value=value(item);return option;}));
}
$('hf-search-form').addEventListener('submit',async event=>{
 event.preventDefault();
 try{const result=await api('/api/models/search?q='+encodeURIComponent($('hf-query').value));if(!session.admin)return;hfOptions('hf-repo',result.models,item=>item.repo,item=>item.repo);$('hf-progress').textContent=`${result.models.length} repositories found.`;$('hf-file').replaceChildren();$('hf-download').disabled=true;}
 catch(error){$('hf-progress').textContent=error.message;}
});
$('hf-files').addEventListener('click',async()=>{
 try{const result=await api('/api/models/files?repo='+encodeURIComponent($('hf-repo').value));if(!session.admin)return;hfOptions('hf-file',result.files,item=>`${item.filename} (${size(item.bytes)})`,item=>item.filename);$('hf-download').disabled=!result.files.length;$('hf-progress').textContent=result.files.length?'Choose a file to download.':'No eligible GGUF files under 3 GB.';}
 catch(error){$('hf-progress').textContent=error.message;}
});
async function pollDownload() {
 if(!session.admin){hfPolling=false;return;}
 try{const result=await api('/api/models/download');if(!session.admin){hfPolling=false;return;}$('hf-progress').textContent=result.state==='downloading'?`Downloaded ${size(result.received_bytes)} / ${size(result.total_bytes)}`:result.state==='complete'?`${result.model} is available in the selector.`:result.error||'';if(result.state==='downloading'){setTimeout(pollDownload,2000);return;}hfPolling=false;if(result.state==='complete')await refreshAdminModels();}
 catch(error){hfPolling=false;$('hf-progress').textContent=error.message;}
}
$('hf-download').addEventListener('click',async()=>{
 try{await api('/api/models/download',{repo:$('hf-repo').value,filename:$('hf-file').value});if(!hfPolling){hfPolling=true;pollDownload();}}
 catch(error){$('hf-progress').textContent=error.message;}
});

async function rememberFact(event) {
  event.preventDefault();
  const epoch = memoryEpoch;
  const button = $('remember-fact');
  button.disabled = true;
  try {
    await api('/api/memory/remember', {text: $('memory-text').value});
    if (!session.admin || epoch !== memoryEpoch) return;
    $('memory-text').value = '';
    $('memory-notice').textContent = 'Fact saved.';
  } catch (error) {
    if (session.admin && epoch === memoryEpoch) {
      if (error.status === 401) {
        session = {admin: false};
        paintSession();
        notice(error.message, true);
      } else $('memory-notice').textContent = error.message;
    }
  } finally {
    button.disabled = false;
  }
}

async function recallFacts(event) {
  event.preventDefault();
  const epoch = memoryEpoch;
  const button = $('recall-facts');
  button.disabled = true;
  try {
    const result = await api('/api/memory/recall?q=' + encodeURIComponent($('memory-query').value));
    if (!session.admin || epoch !== memoryEpoch) return;
    $('memory-results').replaceChildren(...result.hits.map(hit => {
      const item = document.createElement('li');
      item.textContent = hit.text;
      return item;
    }));
    $('memory-notice').textContent = result.hits.length ? `${result.hits.length} saved facts found.` : 'No matching facts.';
  } catch (error) {
    if (session.admin && epoch === memoryEpoch) {
      if (error.status === 401) {
        session = {admin: false};
        paintSession();
        notice(error.message, true);
      } else $('memory-notice').textContent = error.message;
    }
  } finally {
    button.disabled = false;
  }
}

$('remember-form').addEventListener('submit', rememberFact);
$('recall-form').addEventListener('submit', recallFacts);
