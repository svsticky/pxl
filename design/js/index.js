(() => {
  const slot = document.getElementById("search-slot");
  const sections = Array.from(document.querySelectorAll(".year-section"));
  const albums = Array.from(document.querySelectorAll(".album"));
  const noResults = document.getElementById("no-results");

  if (!slot || albums.length === 0) {
    return;
  }

  const wrapper = document.createElement("div");
  wrapper.className = "search-box";

  const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  icon.setAttribute("class", "search-icon");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-width", "2");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML =
    '<circle cx="11" cy="11" r="7"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line>';

  const input = document.createElement("input");
  input.id = "album-search";
  input.type = "search";
  input.className = "search-input";
  input.placeholder = "Filter albums…";
  input.setAttribute("aria-label", "Filter albums by name, date, or academic year");
  input.autocomplete = "off";
  input.spellcheck = false;

  const clearBtn = document.createElement("button");
  clearBtn.type = "button";
  clearBtn.className = "search-clear";
  clearBtn.setAttribute("aria-label", "Clear filter");
  clearBtn.hidden = true;
  clearBtn.innerHTML =
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  wrapper.append(icon, input, clearBtn);
  slot.appendChild(wrapper);

  function formatCount(n) {
    return `${n} album${n === 1 ? "" : "s"}`;
  }

  function applyFilter() {
    const raw = input.value.trim().toLowerCase().replace(/\u2013/g, "-");
    const terms = raw ? raw.split(/\s+/) : [];
    clearBtn.hidden = terms.length === 0;

    let totalVisible = 0;

    for (const section of sections) {
      const cards = Array.from(section.querySelectorAll(".album"));
      let visibleInSection = 0;

      for (const card of cards) {
        const haystack = card.dataset.search || "";
        const match = terms.every((term) => haystack.includes(term));
        card.hidden = !match;
        if (match) {
          visibleInSection += 1;
        }
      }

      section.hidden = visibleInSection === 0;
      const countEl = section.querySelector(".year-count");
      if (countEl) {
        const total = Number(countEl.dataset.total || cards.length);
        countEl.textContent =
          terms.length > 0 && visibleInSection !== total
            ? `${visibleInSection} of ${formatCount(total)}`
            : formatCount(total);
      }
      totalVisible += visibleInSection;
    }

    if (noResults) {
      noResults.hidden = totalVisible > 0;
    }
  }

  input.addEventListener("input", applyFilter);

  clearBtn.addEventListener("click", () => {
    input.value = "";
    applyFilter();
    input.focus();
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.altKey || ev.ctrlKey || ev.metaKey) {
      return;
    }
    const active = document.activeElement;
    const isTyping =
      active &&
      (active.tagName === "INPUT" ||
        active.tagName === "TEXTAREA" ||
        active.isContentEditable);

    if (ev.key === "/" && !isTyping) {
      ev.preventDefault();
      input.focus();
      input.select();
    } else if (ev.key === "Escape" && active === input) {
      if (input.value) {
        input.value = "";
        applyFilter();
      }
      input.blur();
    }
  });
})();
