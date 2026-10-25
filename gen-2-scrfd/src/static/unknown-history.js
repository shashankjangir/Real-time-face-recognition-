"use strict";
(() => {
  const $ = id => document.getElementById(id);
  if (!$('people-unlock')) return;
  let password = '', offset = 0, generation = 0, profiles = [], selected = null;
  const images = new Set();
  const detailImages = new Set();
  const controllers = new Set();
  const status = message => { $('people-status').textContent = message; };
  function releaseImages() {
    for (const url of images) URL.revokeObjectURL(url);
    images.clear();
    releaseDetails();
  }
  function releaseDetails() {
    for (const url of detailImages) URL.revokeObjectURL(url);
    detailImages.clear();
    $('person-photos').replaceChildren();
  }
  function lock() {
    password = ''; generation++;
    $('people-password').value = '';
    for (const controller of controllers) controller.abort();
    releaseImages();
    $('people-grid').replaceChildren();
    $('people-content').hidden = true;
    $('people-unlock').hidden = false;
    $('people-dialog').close();
    selected = null;
    status('Unlock to inspect automatically captured people.');
  }
  async function request(path, options = {}, binary = false) {
    const controller = new AbortController();
    controllers.add(controller);
    const timer = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(path, {...options, signal: controller.signal, cache: 'no-store',
        headers: {'Authorization': 'Bearer '+password, ...(options.headers || {})}});
      if (response.status === 401) { lock(); throw new Error('Enter the enrollment password to unlock history.'); }
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.message || 'History is unavailable.');
      }
      return binary ? await response.blob() : await response.json();
    } finally { clearTimeout(timer); controllers.delete(controller); }
  }
  async function loadImage(person, sample, parent, version, detail = false) {
    try {
      const blob = await request(`/api/unknowns/${person.id}/images/${sample}`, {}, true);
      if (version !== generation || !parent.isConnected || (detail && !$('people-dialog').open)) return;
      const url = URL.createObjectURL(blob); (detail ? detailImages : images).add(url);
      const img = document.createElement('img');
      img.src = url; img.alt = 'Captured observation of '+person.unknown_id;
      parent.append(img);
    } catch (error) {
      if (version === generation && parent.isConnected) parent.textContent = 'Image unavailable';
    }
  }
  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function inspect(person) {
    releaseDetails();
    selected = person;
    $('person-title').textContent = person.unknown_id;
    $('person-details').textContent = `${person.status} · ${person.sessions} detection sessions. First seen ${new Date(person.first_seen).toLocaleString()}. Last seen ${new Date(person.last_seen).toLocaleString()}.`;
    $('person-photos').replaceChildren();
    for (const sample of person.samples) {
      const photo = node('div', '', 'person-photo');
      $('person-photos').append(photo);
      loadImage(person, sample, photo, generation, true);
    }
    if (!person.samples.length) $('person-photos').textContent = 'No retained photographs. The automatic archive may have expired or been deleted.';
    $('memory-person-name').value = person.assigned_name || '';
    $('person-profile').replaceChildren(new Option(person.identity_id ? 'Correct the linked profile name' : 'Create a new enrolled profile', ''));
    for (const profile of profiles) $('person-profile').add(new Option('Link to '+profile.name, String(profile.id)));
    $('memory-person-name').disabled = false;
    $('person-confirm').disabled = person.status === 'Deleted';
    $('person-delete').disabled = person.status === 'Deleted' || !person.samples.length;
    $('person-message').textContent = person.identity_id ? 'Correcting the name updates its enrolled profile. Linking uses the selected profile without replacing its face template.' : 'Confirm only after checking the photographs. Naming enrolls this person for normal access.';
    $('person-events').replaceChildren();
    for (const event of person.naming_history) $('person-events').append(node('li', `${new Date(event.timestamp*1000).toLocaleString()} → ${event.assigned_name}`));
    $('people-dialog').showModal();
  }
  async function load(reset = true) {
    if (reset) { offset = 0; releaseImages(); $('people-grid').replaceChildren(); }
    const version = ++generation;
    $('people-more').disabled = true;
    status('Loading people…');
    try {
      const query = new URLSearchParams({q: $('people-query').value, status: $('people-filter').value, offset});
      const data = await request('/api/unknowns?'+query);
      if (version !== generation) return;
      profiles = data.identities;
      for (const person of data.people) {
        const card = node('button', '', 'person-card'); card.type = 'button';
        const photo = node('span', person.samples.length ? '' : 'No photo', 'person-photo');
        card.append(photo, node('strong', person.assigned_name || person.unknown_id),
          node('span', `${person.unknown_id} · ${person.status}`, 'person-meta'),
          node('span', `${person.sessions} sessions · ${new Date(person.last_seen).toLocaleString()}`, 'person-meta'));
        card.addEventListener('click', () => inspect(person));
        $('people-grid').append(card);
        if (person.samples.length) loadImage(person, person.samples[0], photo, version);
      }
      offset += data.people.length;
      $('people-more').hidden = !data.has_more;
      status(data.storage_error || (data.capture_enabled === false ? 'Automatic capture is paused. Existing history and retention remain active.' :
        ($('people-grid').children.length ? `Automatic photos and embeddings expire after ${data.retention_days} days without a sighting. ID and naming history remain.` : 'No captured people yet. Useful observations from several frames are required.')));
    } catch (error) { if (version === generation) status(error.message); }
    finally { $('people-more').disabled = false; }
  }
  $('people-unlock').addEventListener('submit', async event => {
    event.preventDefault();
    password = $('people-password').value; $('people-password').value = '';
    $('people-unlock').hidden = true; $('people-content').hidden = false;
    await load();
  });
  $('people-lock').addEventListener('click', lock);
  $('people-search').addEventListener('submit', event => { event.preventDefault(); load(); });
  $('people-filter').addEventListener('change', () => load());
  $('people-more').addEventListener('click', () => load(false));
  $('person-close').addEventListener('click', () => $('people-dialog').close());
  $('people-dialog').addEventListener('close', releaseDetails);
  $('person-profile').addEventListener('change', () => { $('memory-person-name').disabled = Boolean($('person-profile').value); });
  $('person-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (!selected) return;
    $('person-confirm').disabled = true;
    const identity = $('person-profile').value;
    const data = identity ? {identity_id: Number(identity)} : {name: $('memory-person-name').value, rename: Boolean(selected.identity_id)};
    try {
      const result = await request(`/api/unknowns/${selected.id}/identify`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
      $('people-dialog').close(); await load(); status(result.storage_error || result.message);
    } catch (error) { $('person-message').textContent = error.message; }
    finally { $('person-confirm').disabled = false; }
  });
  $('person-delete').addEventListener('click', async () => {
    if (!selected || !window.confirm(`Delete retained photos and embeddings for ${selected.unknown_id}? Its history and any confirmed enrollment remain.`)) return;
    $('person-delete').disabled = true;
    try {
      await request(`/api/unknowns/${selected.id}`, {method:'DELETE'});
      $('people-dialog').close(); await load();
    } catch (error) { $('person-message').textContent = error.message; $('person-delete').disabled = false; }
  });
  $('people-export').addEventListener('click', async () => {
    try {
      const blob = await request('/api/unknowns/history.csv', {}, true);
      const url = URL.createObjectURL(blob);
      const link = node('a'); link.href = url; link.download = 'unknown_identity_history.csv'; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { status(error.message); }
  });
  window.addEventListener('pagehide', lock);
})();
