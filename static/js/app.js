(() => {
  const $ = (s) => document.querySelector(s);
  const state = { date: document.body.dataset.today, filter: 'all', assignments: [], members: [] };
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  async function api(url, options = {}) {
    const response = await fetch(url, { ...options, headers: { ...(options.body && !(options.body instanceof FormData) ? {'Content-Type':'application/json'} : {}), 'X-CSRF-Token': document.querySelector('meta[name=csrf-token]')?.content || '', ...options.headers } });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { location.href = '/login'; throw new Error('Your session expired. Please sign in again.'); }
    if (!response.ok) throw new Error(data.error || 'Something went wrong.');
    return data;
  }
  function toast(message) { const el = $('#toast'); el.textContent = message; el.classList.add('show'); setTimeout(() => el.classList.remove('show'), 2600); }
  function showError(message) { const el = $('#global-error'); el.textContent = message; el.classList.remove('hidden'); }
  function renderAssignments() {
    const items = state.assignments.filter(a => state.filter === 'all' || a.status === state.filter);
    $('#reading-summary').textContent = `${items.length} ${items.length === 1 ? 'reading' : 'readings'}`;
    const tbody = $('#assignment-rows');
    if (!items.length) { tbody.innerHTML = `<tr><td colspan="4" class="empty">${state.filter === 'all' ? 'No assignments are saved for this date yet. Use Generate Today’s Calendar to check whether the verified schedule can be created.' : `No ${state.filter} readings for this day.`}</td></tr>`; return; }
    tbody.innerHTML = items.map(a => {
      const portions = Array.isArray(a.readingPortions) ? a.readingPortions : [];
      const endpoint = p => `Surah ${esc(p.startSurahName)} ${esc(p.startSurah)}:${esc(p.startAyah)} → Surah ${esc(p.endSurahName)} ${esc(p.endSurah)}:${esc(p.endAyah)}`;
      const fullRange = a.juzRange ? endpoint({startSurahName:a.juzRange.startSurahName,startSurah:a.juzRange.startSurah,startAyah:a.juzRange.startAyah,endSurahName:a.juzRange.endSurahName,endSurah:a.juzRange.endSurah,endAyah:a.juzRange.endAyah}) : null;
      const portionText = portions.map(p => `${p.label && !p.label.startsWith('Juz ') ? `${esc(p.label)}: ` : ''}${endpoint(p)}`).join('<br>');
      const legacyText = Number.isInteger(a.startSurah) && Number.isInteger(a.startAyah) && Number.isInteger(a.endSurah) && Number.isInteger(a.endAyah) ? endpoint(a) : null;
      const range = portions.length > 1 && fullRange ? `Juz ${esc(a.juz)} complete range: ${fullRange}<br>${portionText}`
        : portions.length ? `Juz ${esc(a.juz)}: ${portionText}`
        : legacyText ? `Juz ${esc(a.juz)}: ${legacyText}`
        : `Juz ${esc(a.juz)}: Reading template missing${a.templateMissingReason ? ` — ${esc(a.templateMissingReason)}` : ''}`;
      const statusLabel = ({pending:'Pending',completed:'Completed',overdue:'Overdue · awaiting report',completed_late:'Completed late'})[a.status] || a.status;
      const canEdit = portions.length <= 1;
      return `<tr><td><div class="person"><span class="person-avatar">${esc((a.memberName||'?').slice(0,1).toUpperCase())}</span>${esc(a.memberName)}</div></td><td><span class="reading-range">${range}</span></td><td><span class="status ${esc(a.status)}">${esc(statusLabel)}</span></td><td class="action-cell"><button class="action-button" data-toggle="${esc(a.id)}" data-status="${esc(a.status)}">${['completed','completed_late'].includes(a.status) ? 'Mark pending' : 'Mark complete'}</button>${canEdit ? `<button class="action-button" data-edit="${esc(a.id)}"> · Edit</button>` : ''}</td></tr>`;
    }).join('');
  }
  function renderMembers() {
    const list = $('#member-list');
    list.innerHTML = state.members.length ? state.members.map(m => `<div class="member-row"><div class="person"><span class="person-avatar">${esc(m.name.slice(0,1).toUpperCase())}</span>${esc(m.name)}</div><span><button class="deactivate" data-edit-member="${esc(m.id)}">Edit</button> <button class="deactivate" data-deactivate="${esc(m.id)}">Deactivate</button></span></div>`).join('') : '<div class="empty">No active members yet. Add the first member to get started.</div>';
    $('#assign-member').innerHTML = state.members.length ? state.members.map(m => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('') : '<option value="">Add a member first</option>';
    $('#open-assignment').disabled = !state.members.length;
  }
  async function loadDashboard() {
    $('#assignment-rows').innerHTML = '<tr><td colspan="4" class="empty">Loading readings…</td></tr>';
    try {
      const data = await api(`/api/dashboard?date=${encodeURIComponent(state.date)}`);
      state.assignments = data.assignments;
      $('#member-count').textContent = data.totalMembers;
      $('#assigned-member-note').textContent = `${data.assignedMembers} individuals · ${data.assignmentSlots} assignment slots`;
      $('#completed-count').textContent = data.completed;
      $('#pending-count').textContent = data.pending;
      $('#overdue-count').textContent = data.overdue;
      $('#completed-late-count').textContent = data.completedLate;
      renderAssignments();
      $('#global-error').classList.add('hidden');
    } catch (error) { showError(error.message); $('#assignment-rows').innerHTML = `<tr><td colspan="4" class="empty">${esc(error.message)}</td></tr>`; }
  }
  async function loadMembers() {
    try { const data = await api('/api/members'); state.members = data.members; renderMembers(); }
    catch (error) { showError(error.message); $('#member-list').innerHTML = `<div class="empty">${esc(error.message)}</div>`; }
  }
  function modal(id, open) { $(`#${id}`).classList.toggle('hidden', !open); }
  document.querySelectorAll('[data-close]').forEach(button => button.addEventListener('click', () => modal(button.dataset.close, false)));
  document.querySelectorAll('.modal-backdrop').forEach(backdrop => backdrop.addEventListener('click', e => { if (e.target === backdrop) modal(backdrop.id, false); }));
  function clearAssignmentForm() {
    $('#assignment-form').reset();
    $('#assign-member').disabled = false;
    $('#assign-juz').value = 1;
    $('#assign-date').value = state.date;
    $('#assignment-date').value = state.date;
    $('#assignment-error').textContent = '';
    delete $('#assignment-form').dataset.editId;
  }
  $('#open-assignment').addEventListener('click', () => { clearAssignmentForm(); $('#assignment-modal-title').textContent = 'Assign a Juz'; modal('assignment-modal', true); });
  $('#open-member').addEventListener('click', () => { $('#member-error').textContent = ''; $('#member-name').value = ''; $('#member-phone').value = ''; $('#member-modal-title').textContent = 'Add a member'; delete $('#member-form').dataset.editId; modal('member-modal', true); $('#member-name').focus(); });
  $('#assignment-date').addEventListener('change', e => { state.date = e.target.value; history.replaceState(null, '', `/?date=${encodeURIComponent(state.date)}`); loadDashboard(); });
  document.querySelectorAll('.filter').forEach(button => button.addEventListener('click', () => { state.filter = button.dataset.filter; document.querySelectorAll('.filter').forEach(b => b.classList.toggle('active', b === button)); renderAssignments(); }));
  $('#assignment-rows').addEventListener('click', async e => {
    const toggle = e.target.closest('[data-toggle]'); const edit = e.target.closest('[data-edit]');
    try {
      if (toggle) { const status = ['completed','completed_late'].includes(toggle.dataset.status) ? 'pending' : 'completed'; await api(`/api/assignments/${toggle.dataset.toggle}`, {method:'PATCH', body:JSON.stringify({status})}); await loadDashboard(); await loadFollowUp(); toast(status === 'completed' ? 'Reading marked complete.' : 'Reading marked pending.'); }
      if (edit) { const item = state.assignments.find(a => a.id === edit.dataset.edit); clearAssignmentForm(); $('#assignment-form').dataset.editId = item.id; $('#assignment-modal-title').textContent = 'Edit assignment'; $('#assign-member').value = item.memberId; $('#assign-member').disabled = true; $('#assign-juz').value = item.juz; $('#start-surah').value = item.startSurah ?? ''; $('#start-ayah').value = item.startAyah ?? ''; $('#end-surah').value = item.endSurah ?? ''; $('#end-ayah').value = item.endAyah ?? ''; if ((item.readingPortions || []).length > 1) { toast('This assignment has multiple portions; edit each portion in its Juz template.'); return; } $('#assign-date').value = item.date.slice(0,10); modal('assignment-modal', true); }
    } catch (error) { toast(error.message); }
  });
  $('#assignment-form').addEventListener('submit', async e => {
    e.preventDefault(); const button = e.submitter; button.disabled = true; $('#assignment-error').textContent = '';
    const payload = { memberId: $('#assign-member').value, juz: Number($('#assign-juz').value), date: $('#assign-date').value,
      startSurah: Number($('#start-surah').value), startAyah: Number($('#start-ayah').value),
      endSurah: Number($('#end-surah').value), endAyah: Number($('#end-ayah').value) };
    try {
      if (e.currentTarget.dataset.editId) { const id = e.currentTarget.dataset.editId; const old = state.assignments.find(a => a.id === id); await api(`/api/assignments/${id}`, {method:'PATCH',body:JSON.stringify({juz:payload.juz,date:payload.date,startSurah:payload.startSurah,startAyah:payload.startAyah,endSurah:payload.endSurah,endAyah:payload.endAyah})}); if (old.date.slice(0,10) !== payload.date) state.date = payload.date; }
      else await api('/api/assignments', {method:'POST',body:JSON.stringify(payload)});
      $('#assignment-date').value = state.date; modal('assignment-modal', false); await loadDashboard(); toast('Assignment saved.');
    } catch (error) { $('#assignment-error').textContent = error.message; } finally { button.disabled = false; }
  });
  $('#member-form').addEventListener('submit', async e => { e.preventDefault(); const button = e.submitter; button.disabled = true; $('#member-error').textContent = ''; try { const id=e.currentTarget.dataset.editId; if(id) await api(`/api/members/${id}`,{method:'PATCH',body:JSON.stringify({name:$('#member-name').value.trim(),phone:$('#member-phone').value.trim()})}); else await api('/api/members',{method:'POST',body:JSON.stringify({name:$('#member-name').value.trim(),phone:$('#member-phone').value.trim()})}); modal('member-modal',false); await loadMembers(); await loadDashboard(); toast(id ? 'Member updated.' : 'Member added.'); } catch (error) { $('#member-error').textContent = error.message; } finally { button.disabled = false; } });
  $('#member-list').addEventListener('click', async e => { const edit=e.target.closest('[data-edit-member]'); if(edit){const member=state.members.find(m=>m.id===edit.dataset.editMember); $('#member-error').textContent=''; $('#member-name').value=member.name; $('#member-phone').value=member.phone||''; $('#member-modal-title').textContent='Edit member'; $('#member-form').dataset.editId=member.id; modal('member-modal',true); return;} const button = e.target.closest('[data-deactivate]'); if (!button) return; if (!confirm('Deactivate this member? Existing assignment history will be kept.')) return; try { await api(`/api/members/${button.dataset.deactivate}`,{method:'PATCH',body:JSON.stringify({active:false})}); await loadMembers(); await loadDashboard(); toast('Member deactivated.'); } catch (error) { toast(error.message); } });
  $('#generate-calendar').addEventListener('click', async e => { const b=e.currentTarget; b.disabled=true; $('#calendar-message').classList.add('hidden'); try { const d=await api('/api/calendar/generate',{method:'POST',body:JSON.stringify({date:state.date})}); $('#calendar-message').textContent=`Created ${d.assignmentsCreated} individual assignments in ${d.assignmentSlots} slots.${d.warnings.length ? ' Notes: '+d.warnings.join(' ') : ''}`; $('#calendar-message').classList.remove('hidden'); toast('Calendar generated.'); await loadDashboard(); } catch(error){ $('#calendar-message').textContent=error.message; $('#calendar-message').classList.remove('hidden'); } finally { b.disabled=false; } });
  $('#export-calendar').addEventListener('click',()=>{ location.href=`/api/calendar.xlsx?date=${encodeURIComponent(state.date)}`; });
  $('#whatsapp-announcement').addEventListener('click',async()=>{try{const d=await api(`/api/announcement?date=${encodeURIComponent(state.date)}`);$('#announcement-text').value=d.text;modal('announcement-modal',true);}catch(e){toast(e.message);}});
  $('#copy-announcement').addEventListener('click',async()=>{try{await navigator.clipboard.writeText($('#announcement-text').value);toast('Announcement copied. Paste it into WhatsApp.');}catch(e){$('#announcement-text').select();document.execCommand('copy');toast('Announcement copied. Paste it into WhatsApp.');}});
  $('#personal-links').addEventListener('click',async()=>{try{const d=await api('/api/completion-links',{method:'POST',body:JSON.stringify({date:state.date})});$('#links-list').innerHTML=d.links.map(x=>`<div class="member-row"><div>${esc(x.memberName)} · Juz ${esc(x.juz)}${x.phone?`<small class="muted"> · ${esc(x.phone)}</small>`:''}</div><span><button class="action-button" data-copy-link="${esc(x.link)}">Copy link</button> <button class="action-button" data-link-whatsapp="${esc(x.assignmentId)}">Send WhatsApp</button></span></div>`).join('')||'<div class="empty">No assignments for this date.</div>';modal('links-modal',true);}catch(e){toast(e.message);}});
  $('#links-list').addEventListener('click',async e=>{
    const copy=e.target.closest('[data-copy-link]');
    if(copy){try{await navigator.clipboard.writeText(copy.dataset.copyLink);toast('Personal link copied.');}catch(e){toast('Could not copy link.');}return;}
    const send=e.target.closest('[data-link-whatsapp]');
    if(!send)return;
    send.disabled=true;
    try{const result=await api(`/api/assignments/${send.dataset.linkWhatsapp}/whatsapp`,{method:'POST',body:JSON.stringify({messageType:'assignment'})});send.textContent=result.alreadySent?'Already sent':'WhatsApp accepted';toast(result.alreadySent?'This assignment message was already sent.':'WhatsApp accepted the assignment message.');}
    catch(error){send.disabled=false;toast(error.message);}
  });
  async function loadFollowUp() {
    const list=$('#follow-up-list');
    list.innerHTML='<div class="empty">Loading…</div>';
    try {
      const data=await api('/api/follow-up');
      list.innerHTML=data.members.length ? data.members.map(member=>{
        const readings=(member.missedReadings||[]).map(reading=>{
          const dateLabel=new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'}).format(new Date(`${reading.date}T12:00:00`));
          const action=reading.whatsappSent?'<span class="status completed">WhatsApp accepted</span>':`<button class="action-button" data-whatsapp-assignment="${esc(reading.assignmentId)}">Send WhatsApp</button>`;
          return `<div class="follow-up-reading"><small class="muted">${esc(dateLabel)} · Juz ${esc(reading.juz)}</small>${action}</div>`;
        }).join('');
        return `<div class="member-row follow-up-member"><div class="follow-up-member-main"><div class="person"><span class="person-avatar">${esc(member.memberName.slice(0,1).toUpperCase())}</span>${esc(member.memberName)}</div><div class="follow-up-readings">${readings}</div></div></div>`;
      }).join('') : '<div class="empty">No members to follow up.</div>';
    } catch(error) { list.innerHTML=`<div class="empty">${esc(error.message)}</div>`; }
  }
  $('#refresh-follow-up').addEventListener('click',loadFollowUp);
  $('#follow-up-list').addEventListener('click',async e=>{
    const button=e.target.closest('[data-whatsapp-assignment]');
    if(!button)return;
    button.disabled=true;
    try {
      const result=await api(`/api/assignments/${button.dataset.whatsappAssignment}/whatsapp`,{method:'POST',body:JSON.stringify({messageType:'overdue'})});
      toast(result.alreadySent?'This overdue follow-up was already sent.':'WhatsApp accepted the overdue follow-up.');
      await loadFollowUp();
    } catch(error) { button.disabled=false; toast(error.message); }
  });
  const date = new Date(`${state.date}T12:00:00`); $('#today-label').textContent = new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'}).format(date);
  loadDashboard(); loadMembers(); loadFollowUp();
})();
