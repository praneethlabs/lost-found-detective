document.addEventListener("DOMContentLoaded", () => {
  // Accessible mobile navigation toggle
  const navToggle = document.querySelector(".nav-toggle");
  const primaryNav = document.getElementById("primary-nav");
  if (navToggle && primaryNav) {
    navToggle.addEventListener("click", () => {
      const expanded = navToggle.getAttribute("aria-expanded") === "true";
      navToggle.setAttribute("aria-expanded", String(!expanded));
      primaryNav.classList.toggle("is-open", !expanded);
    });
  }

  // Real-time local clock & timezone offset for datetime-local inputs
  const tzOffsetInput = document.getElementById("tz_offset_minutes");
  const eventTimeInput = document.getElementById("event_time");
  if (tzOffsetInput) {
    tzOffsetInput.value = String(new Date().getTimezoneOffset());
  }
  if (eventTimeInput && eventTimeInput.dataset.autofillLocal === "true") {
    const now = new Date();
    const localIso = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
    eventTimeInput.value = localIso;
  }

  // Campus zone selector auto-fills default lat/lon coordinates
  const zoneSelect = document.querySelector("[data-zone-select='true']");
  const latInput = document.getElementById("latitude");
  const lonInput = document.getElementById("longitude");
  if (zoneSelect && latInput && lonInput) {
    zoneSelect.addEventListener("change", () => {
      const option = zoneSelect.options[zoneSelect.selectedIndex];
      if (!option) return;
      const lat = option.getAttribute("data-lat");
      const lon = option.getAttribute("data-lon");
      if (lat && lon) {
        latInput.value = lat;
        lonInput.value = lon;
      }
    });
  }

  // Image upload preview
  const imageInput = document.querySelector("[data-image-input='true']");
  const previewWrap = document.getElementById("image-preview-wrap");
  const previewImg = document.getElementById("image-preview");
  if (imageInput && previewWrap && previewImg) {
    imageInput.addEventListener("change", () => {
      const file = imageInput.files && imageInput.files[0];
      if (!file) {
        previewWrap.hidden = true;
        previewImg.removeAttribute("src");
        return;
      }
      const reader = new FileReader();
      reader.onload = (ev) => {
        if (ev.target && typeof ev.target.result === "string") {
          previewImg.src = ev.target.result;
          previewWrap.hidden = false;
        }
      };
      reader.readAsDataURL(file);
    });
  }
});
