// Kullanım rehberi: "?" düğmesi, ilk girişte küçük not, adım adım pencere (gerçek ekranda aydınlatma ya da görselli kart)
// ve cevaptaki "i" kutuları. Ekrana kendiliğinden açılan bir şey yok. Metinler i18n.js'te, görseller static/guide/ altında.
// Bu betik app.js ve i18n.js'ten sonra yüklenir (t, uiLanguage, icons, escapeHtml, setTab onlardan gelir).

(() => {
  const SEEN_KEY = "citedesk.guide";        // "seen": not gösterildi ya da rehber açıldı; bir daha çıkmaz
  const IMAGE_DIR = "/static/guide/";
  const NOTE_DELAY_MS = 900;                // not, sayfa yerleştikten biraz sonra gelir
  const MARGIN = 12;                        // kutuların ekran kenarından en az uzaklığı
  const SPOT_PADDING = 6;                   // aydınlatılan yerin çevresindeki pay
  const RESIZE_DELAY_MS = 150;
  const OPEN_GUARD_MS = 450;               // açılış tıklamasının (çift tıklama) pencereyi hemen kapatmaması için

  // Her adım: başlık/metin anahtarı, simge, isteğe bağlı görsel (dosya adı), gerçek ekranda aydınlatılacak yer
  // (CSS seçicileri; hepsi görünüyorsa aydınlatılır, görünmüyorsa görselli kart gösterilir) ve görseldeki işaret numarası
  const ADD_TARGETS = ["#dropzone", "#ytForm", "#webForm"];
  const LINK_TARGETS = ["#ytForm", "#webForm"];
  const SECTIONS = [
    { icon: "mouse-pointer-click", title: "guide_use_title", steps: [
      { title: "guide_use_1_title", text: "guide_use_1_text", icon: "cloud-upload", image: "add", target: ADD_TARGETS },
      { title: "guide_use_2_title", text: "guide_use_2_text", icon: "files", image: "select", target: [".tabs", "#docList"], tab: "docs" },
      { title: "guide_use_3_title", text: "guide_use_3_text", icon: "messages-square", image: "ask", target: ["#composerBox"] },
      { title: "guide_use_4_title", text: "guide_use_4_text", icon: "quote", image: "source" },
    ] },
    { icon: "badge-check", title: "guide_read_title", steps: [
      { title: "guide_read_1_title", text: "guide_read_1_text", icon: "badge-check", image: "read-answer", marker: 1 },
      { title: "guide_read_2_title", text: "guide_read_2_text", icon: "quote", image: "read-sources", marker: 2 },
      { title: "guide_read_3_title", text: "guide_read_3_text", icon: "globe", image: "read-web", marker: 3 },
      { title: "guide_read_4_title", text: "guide_read_4_text", icon: "lightbulb", image: "read-explain", marker: 4 },
      { title: "guide_read_5_title", text: "guide_read_5_text", icon: "scan-text" },
    ] },
    { icon: "scale", title: "guide_legal_title", steps: [
      { title: "guide_legal_1_title", text: "guide_legal_1_text", icon: "scale", target: ['.mode-switch [data-mode="legal"]'] },
      { title: "guide_legal_2_title", text: "guide_legal_2_text", icon: "shield-alert", image: "legal" },
    ] },
    { icon: "layers", title: "guide_more_title", steps: [
      { title: "guide_more_1_title", text: "guide_more_1_text", icon: "circle-play", image: "links", target: LINK_TARGETS },
      { title: "guide_more_2_title", text: "guide_more_2_text", icon: "scan-text" },
      { title: "guide_more_3_title", text: "guide_more_3_text", icon: "clock" },
    ] },
  ];

  const guide = { open: false, section: null, step: 0 };
  let root, dim, spot, card, head, body, foot, note, pop, popButton, popPinned = false;
  let openedAt = 0, scrollFrame = 0;
  const helpButton = document.getElementById("helpBtn");
  const appRoot = document.getElementById("app");

  // ---------- Küçük yardımcılar ----------
  // Tarayıcı saklamayı engellerse (ör. gizli pencere) not her açılışta çıkabilir; rehber yine çalışır
  const markSeen = () => {
    try { localStorage.setItem(SEEN_KEY, "seen"); } catch { return; }
  };
  const wasSeen = () => {
    try { return localStorage.getItem(SEEN_KEY) === "seen"; } catch { return false; }
  };
  const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
  const html = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.innerHTML = content;
    return node;
  };
  let resizeTimer = null;
  const afterResize = (callback) => { clearTimeout(resizeTimer); resizeTimer = setTimeout(callback, RESIZE_DELAY_MS); };

  // Seçicilerin birleşik kutusu; hepsi görünür ve ekranın içindeyse döner, değilse null
  function targetRect(selectors) {
    const viewer = document.getElementById("viewer");
    if (document.querySelector(".app.viewer-open") && viewer && getComputedStyle(viewer).position === "fixed") return null;   // telefonda panel her şeyi örter
    let box = null;
    for (const selector of selectors) {
      const node = document.querySelector(selector);
      const rect = node && node.getBoundingClientRect();
      if (!rect || rect.width === 0 || rect.height === 0) return null;
      box = box
        ? { left: Math.min(box.left, rect.left), top: Math.min(box.top, rect.top), right: Math.max(box.right, rect.right), bottom: Math.max(box.bottom, rect.bottom) }
        : { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
    }
    const onScreen = box && box.left >= -1 && box.top >= -1 && box.right <= innerWidth + 1 && box.bottom <= innerHeight + 1;
    return onScreen ? box : null;
  }

  // ---------- Pencere ----------
  function buildRoot() {
    root = html("div", "guide-root");
    root.hidden = true;
    dim = html("div", "guide-dim");
    spot = html("div", "guide-spot");
    card = html("div", "guide-card");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    card.setAttribute("aria-labelledby", "guideTitle");
    card.tabIndex = -1;
    head = html("div", "guide-head");
    body = html("div", "guide-body");
    body.setAttribute("aria-live", "polite");
    foot = html("div", "guide-foot");
    card.append(head, body, foot);
    root.append(dim, spot, card);
    document.body.appendChild(root);
    root.addEventListener("click", (event) => {
      if (event.target === root && performance.now() - openedAt > OPEN_GUARD_MS) closeGuide();
      const lang = event.target.closest("[data-guide-lang]");
      if (lang) {
        switchLanguage(lang.dataset.guideLang);   // app.js: sayfa ve açık rehber yeni dille çizilir
        focusFirst(`[data-guide-lang="${lang.dataset.guideLang}"]`);
        return;
      }
      const action = event.target.closest("[data-guide-action]");
      if (!action) return;
      const name = action.dataset.guideAction;
      if (name === "close") closeGuide();
      else if (name === "menu") showMenu();
      else if (name === "prev") moveStep(-1);
      else if (name === "next") moveStep(1);
      else if (name === "section") showStep(Number(action.dataset.index), 0);
    });
  }

  function openGuide(sectionIndex = null) {
    if (guide.open) return;
    if (!root) buildRoot();
    openedAt = performance.now();
    hidePop();
    hideNote();
    markSeen();
    guide.open = true;
    appRoot.inert = true;
    root.hidden = false;
    if (sectionIndex === null) showMenu(); else showStep(sectionIndex, 0);
  }

  function closeGuide() {
    if (!guide.open) return;
    guide.open = false;
    root.hidden = true;
    appRoot.inert = false;
    helpButton.focus();
  }

  // Başlığın sağı: TR/EN düğmeleri (uygulama rehber açıkken tıklanamaz, bu yüzden dil burada da değişir) ve kapat
  const headTools = () => `<div class="guide-lang" role="group" aria-label="${escapeHtml(t("language_switch"))}">
      ${["tr", "en"].map((code) => `<button type="button" data-guide-lang="${code}" lang="${code}" aria-pressed="${code === uiLanguage}">${code.toUpperCase()}</button>`).join("")}
    </div>
    <button class="guide-close" type="button" data-guide-action="close" aria-label="${escapeHtml(t("guide_close"))}"><i data-lucide="x"></i></button>`;

  function resetCardPlace() {
    card.classList.remove("placed", "spot", "media-side", "media-top", "has-media", "menu");
    card.style.left = card.style.top = "";
    spot.hidden = true;
    dim.hidden = false;
  }

  function focusFirst(selector) {
    const node = card.querySelector(selector);
    if (node) node.focus({ preventScroll: true });
  }

  function showMenu({ focus = true } = {}) {
    guide.section = null;
    resetCardPlace();
    card.classList.add("menu");
    head.innerHTML = `<h2 class="guide-title" id="guideTitle">${escapeHtml(t("guide_menu_title"))}</h2>${headTools()}`;
    body.innerHTML = `<p class="guide-lead">${escapeHtml(t("guide_menu_text"))}</p>
      <div class="guide-menu">${SECTIONS.map((section, index) => `
        <button class="guide-section" type="button" data-guide-action="section" data-index="${index}">
          <span class="guide-section-icon"><i data-lucide="${section.icon}"></i></span>
          <span class="guide-section-text"><b>${escapeHtml(t(section.title))}</b></span>
          <small>${escapeHtml(t("guide_steps", { count: section.steps.length }))}</small>
          <i data-lucide="chevron-right"></i>
        </button>`).join("")}</div>`;
    foot.innerHTML = "";
    icons();
    if (focus) focusFirst(".guide-section");
  }

  function moveStep(delta) {
    const section = SECTIONS[guide.section];
    const next = guide.step + delta;
    if (next < 0) showMenu();
    else if (next >= section.steps.length) showMenu();
    else showStep(guide.section, next);
  }

  function mediaHtml(step) {
    const label = escapeHtml(t(step.title));
    if (step.image) {
      return `<div class="guide-media"><img src="${IMAGE_DIR}${step.image}-${uiLanguage}.webp" alt="${label}" decoding="async"></div>`;
    }
    return `<div class="guide-media icon"><i data-lucide="${step.icon}"></i></div>`;
  }

  function stepHtml(step) {
    const marker = step.marker ? `<span class="guide-num">${step.marker}</span>` : "";
    return `<div class="guide-step"><h3>${marker}${escapeHtml(t(step.title))}</h3><p>${escapeHtml(t(step.text))}</p></div>`;
  }

  // Kartı aydınlatılan yerin yanına koyar (sağ, üst, alt, sol sırasıyla); hiçbiri sığmazsa false
  function placeCard(rect) {
    const width = card.offsetWidth, height = card.offsetHeight;
    const middleX = clamp(rect.left + (rect.right - rect.left) / 2 - width / 2, MARGIN, innerWidth - width - MARGIN);
    const middleY = clamp(rect.top + (rect.bottom - rect.top) / 2 - height / 2, MARGIN, innerHeight - height - MARGIN);
    const options = [
      [rect.right + MARGIN + width <= innerWidth - MARGIN, rect.right + MARGIN, middleY],
      [rect.top - MARGIN - height >= MARGIN, middleX, rect.top - MARGIN - height],
      [rect.bottom + MARGIN + height <= innerHeight - MARGIN, middleX, rect.bottom + MARGIN],
      [rect.left - MARGIN - width >= MARGIN, rect.left - MARGIN - width, middleY],
    ];
    const fit = options.find(([fits]) => fits);
    if (!fit) return false;
    card.classList.add("placed");
    card.style.left = `${fit[1]}px`;
    card.style.top = `${fit[2]}px`;
    return true;
  }

  function showSpot(rect) {
    spot.hidden = false;
    dim.hidden = true;
    spot.style.left = `${rect.left - SPOT_PADDING}px`;
    spot.style.top = `${rect.top - SPOT_PADDING}px`;
    spot.style.width = `${rect.right - rect.left + SPOT_PADDING * 2}px`;
    spot.style.height = `${rect.bottom - rect.top + SPOT_PADDING * 2}px`;
  }

  function footHtml(isLast) {
    return `<button class="guide-skip" type="button" data-guide-action="close">${escapeHtml(t("guide_skip"))}</button>
      <span class="guide-foot-space"></span>
      <span class="guide-counter">${guide.step + 1} / ${SECTIONS[guide.section].steps.length}</span>
      <button class="btn btn-ghost" type="button" data-guide-action="prev">${escapeHtml(t("guide_back"))}</button>
      <button class="btn btn-primary" type="button" data-guide-action="next">${escapeHtml(t(isLast ? "guide_done" : "guide_next"))}</button>`;
  }

  // Bir adım gösterir: gerçek ekranda aydınlatma, olmazsa görselli (ya da simgeli) kart
  function showStep(sectionIndex, stepIndex, { focus = true } = {}) {
    guide.section = sectionIndex;
    guide.step = stepIndex;
    const section = SECTIONS[sectionIndex];
    const step = section.steps[stepIndex];
    if (step.tab && typeof setTab === "function") setTab(step.tab);
    resetCardPlace();
    card.classList.remove("menu");
    head.innerHTML = `<button class="guide-back" type="button" data-guide-action="menu" aria-label="${escapeHtml(t("guide_menu_back"))}"><i data-lucide="chevron-left"></i></button>
      <h2 class="guide-title" id="guideTitle">${escapeHtml(t(section.title))}</h2>${headTools()}`;
    foot.innerHTML = footHtml(stepIndex === section.steps.length - 1);

    const rect = step.target ? targetRect(step.target) : null;
    let spotted = false;
    if (rect) {
      body.innerHTML = stepHtml(step);
      card.classList.add("spot");
      showSpot(rect);
      spotted = placeCard(rect);
      if (!spotted) resetCardPlace();
    }
    if (!spotted) {
      card.classList.add("has-media", step.image ? "media-top" : "media-side");
      body.innerHTML = mediaHtml(step) + stepHtml(step);
      const image = body.querySelector(".guide-media img");
      if (image) {
        image.addEventListener("error", () => {   // görsel yüklenemezse simgeli kutu
          image.parentElement.replaceWith(html("div", "guide-media icon", `<i data-lucide="${step.icon}"></i>`));
          icons();
        });
      }
    }
    icons();
    if (focus) focusFirst("[data-guide-action=next]");
  }

  // Dil ya da ekran boyutu değişince açık rehber yeniden çizilir (odak yerinde kalır)
  function refreshGuide() {
    if (!guide.open) return;
    const active = document.activeElement;
    const selector = active && card.contains(active)
      ? ["data-guide-lang", "data-guide-action", "data-index"].filter((name) => active.hasAttribute(name))
          .map((name) => `[${name}="${active.getAttribute(name)}"]`).join("")
      : "";
    if (guide.section === null) showMenu({ focus: false });
    else showStep(guide.section, guide.step, { focus: false });
    if (selector) focusFirst(selector);
  }

  function trapTab(event) {
    const items = [...card.querySelectorAll("button:not([disabled]), [href], [tabindex]:not([tabindex='-1'])")];
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if (!card.contains(document.activeElement)) {
      event.preventDefault();
      first.focus();
    } else if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  // ---------- İlk giriş notu ----------
  function buildNote() {
    note = html("div", "guide-note");
    note.setAttribute("role", "region");
    note.innerHTML = `<p></p><div class="guide-note-actions"><button class="btn btn-primary" type="button" data-note="show"></button></div>
      <button class="guide-note-x" type="button" data-note="dismiss"><i data-lucide="x"></i></button>`;
    note.addEventListener("click", (event) => {
      const action = event.target.closest("[data-note]");
      if (!action) return;
      if (action.dataset.note === "show") openGuide();
      else { markSeen(); hideNote(); }
    });
    document.body.appendChild(note);
    updateNote();
    icons();
    helpButton.classList.add("attention");
  }

  function updateNote() {
    if (!note) return;
    note.setAttribute("aria-label", t("guide_open"));
    note.querySelector("p").textContent = t("guide_note_text");
    note.querySelector("[data-note=show]").textContent = t("guide_note_show");
    note.querySelector("[data-note=dismiss]").setAttribute("aria-label", t("guide_note_dismiss"));
    positionNote();
  }

  function positionNote() {
    if (!note) return;
    const target = helpButton.getBoundingClientRect();
    const width = note.offsetWidth;
    const left = clamp(target.right - width, MARGIN, innerWidth - width - MARGIN);
    note.style.left = `${left}px`;
    note.style.top = `${target.bottom + 14}px`;
    note.style.setProperty("--arrow-x", `${target.left + target.width / 2 - left}px`);
  }

  function hideNote() {
    if (note) note.remove();
    note = null;
    helpButton.classList.remove("attention");
  }

  // ---------- "i" kutuları ----------
  function buildPop() {
    pop = html("div", "info-pop");
    pop.id = "infoPop";
    pop.setAttribute("role", "tooltip");
    pop.hidden = true;
    document.body.appendChild(pop);
  }

  function showPop(button) {
    if (!pop) buildPop();
    if (popButton && popButton !== button) popButton.setAttribute("aria-expanded", "false");
    popButton = button;
    pop.textContent = t(button.dataset.tipKey);
    pop.hidden = false;
    const rect = button.getBoundingClientRect();
    const width = pop.offsetWidth;
    pop.style.left = `${clamp(rect.left + rect.width / 2 - width / 2, MARGIN, innerWidth - width - MARGIN)}px`;
    const below = rect.bottom + 8;
    pop.style.top = `${below + pop.offsetHeight > innerHeight - MARGIN ? Math.max(MARGIN, rect.top - 8 - pop.offsetHeight) : below}px`;
    button.setAttribute("aria-expanded", "true");
    button.setAttribute("aria-describedby", "infoPop");
  }

  function hidePop() {
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    popPinned = false;
    if (popButton) {
      popButton.setAttribute("aria-expanded", "false");
      popButton.removeAttribute("aria-describedby");
    }
    popButton = null;
  }

  const canHover = window.matchMedia("(hover: hover)").matches;
  // Capture aşamasında: "i" tıklaması üstündeki başlığın ya da kartın kendi işini tetiklemesin
  document.addEventListener("click", (event) => {
    const tip = event.target.closest(".info-tip");
    if (tip) {
      event.preventDefault();
      event.stopPropagation();
      if (popButton === tip && (popPinned || !canHover)) hidePop();
      else { showPop(tip); popPinned = true; }
      return;
    }
    if (pop && !pop.hidden) hidePop();
    if (event.target.closest("[data-guide-open]")) openGuide();
  }, true);
  if (canHover) {
    document.addEventListener("mouseover", (event) => {
      const tip = event.target.closest(".info-tip");
      if (tip && !popPinned) showPop(tip);
    });
    document.addEventListener("mouseout", (event) => {
      if (event.target.closest(".info-tip") && !popPinned) hidePop();
    });
  }
  // Sayfa ya da liste kaydırılınca aydınlatma yeni yerinde çizilir (rehberin kendi kaydırması hariç)
  document.addEventListener("scroll", (event) => {
    hidePop();
    if (!guide.open || (card && card.contains(event.target)) || scrollFrame) return;
    scrollFrame = requestAnimationFrame(() => { scrollFrame = 0; refreshGuide(); });
  }, true);

  // ---------- Klavye ----------
  // Capture aşamasında: rehber ya da "i" kutusu açıkken Esc yalnızca onu kapatır (PDF paneli açık kalır)
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && (guide.open || (pop && !pop.hidden))) {
      event.stopImmediatePropagation();
      event.preventDefault();
      if (guide.open) closeGuide(); else hidePop();
      return;
    }
    if (!guide.open) return;
    if (event.key === "Tab") trapTab(event);
    else if (guide.section !== null && event.key === "ArrowRight") { event.preventDefault(); moveStep(1); }
    else if (guide.section !== null && event.key === "ArrowLeft") { event.preventDefault(); moveStep(-1); }
  }, true);

  // ---------- Başlangıç ----------
  helpButton.addEventListener("click", () => openGuide());
  window.addEventListener("resize", () => afterResize(() => { refreshGuide(); positionNote(); hidePop(); }));
  document.addEventListener("citedesk:language", () => { updateNote(); refreshGuide(); hidePop(); });
  if (!wasSeen()) {
    setTimeout(() => { if (!wasSeen() && !guide.open) buildNote(); }, NOTE_DELAY_MS);
  }
})();
