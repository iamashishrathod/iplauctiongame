(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = { teams: [], players: [], rooms: [] };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  async function api(url, options = {}) {
    const isForm = options.body instanceof FormData;
    const opts = {
      credentials: "same-origin",
      ...options,
      headers: isForm ? options.headers || {} : { "Content-Type": "application/json", ...(options.headers || {}) },
    };
    const res = await fetch(url, opts);
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) throw new Error((data && data.detail) || `Error (${res.status})`);
    return data;
  }

  async function uploadFile(file) {
    const fd = new FormData();
    fd.append("file", file);
    const res = await api("/api/admin/upload", { method: "POST", body: fd });
    return res.url;
  }

  function switchTab(tab) {
    document.querySelectorAll("[data-adm-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.admTab === tab);
    });
    $("admTabOverview").classList.toggle("hidden", tab !== "overview");
    $("admTabTeams").classList.toggle("hidden", tab !== "teams");
    $("admTabPlayers").classList.toggle("hidden", tab !== "players");
    $("admTabSettings").classList.toggle("hidden", tab !== "settings");
    $("admTabRooms").classList.toggle("hidden", tab !== "rooms");
  }

  function showAuth(authed) {
    $("adminLoginView").classList.toggle("hidden", authed);
    $("adminAppView").classList.toggle("hidden", !authed);
  }

  async function loadAll() {
    const [ov, teamsRes, playersRes, settings, roomsRes] = await Promise.all([
      api("/api/admin/overview"),
      api("/api/admin/teams"),
      api("/api/admin/players"),
      api("/api/admin/settings"),
      api("/api/admin/rooms"),
    ]);
    state.teams = teamsRes.teams || [];
    state.players = playersRes.players || [];
    state.rooms = roomsRes.rooms || [];

    renderOverview(ov);
    renderTeams();
    renderPlayers();
    renderSettings(settings);
    renderRooms();
  }

  function renderOverview(ov) {
    $("admKpis").innerHTML = [
      [ov.teams, "Active Teams"],
      [ov.players, "Active Players"],
      [ov.rooms, "Total Rooms"],
      [ov.live_rooms, "Live Auctions"],
      [ov.users, "Registered Users"],
    ]
      .map(([n, l]) => `<div class="kpi-card"><div class="num">${esc(n)}</div><div class="lbl">${esc(l)}</div></div>`)
      .join("");

    const sb = ov.set_breakdown || {};
    $("admSetBreakdown").innerHTML = ["2Cr", "1.5Cr", "Bat", "WK", "All", "Fast", "Spin"]
      .map((k) => `<div class="set-chip"><strong>${esc(sb[k] || 0)}</strong><span>${esc(k)}</span></div>`)
      .join("");
  }

  function renderTeams() {
    $("admTeamsBody").innerHTML = state.teams
      .map(
        (t) => `
        <tr>
          <td>
            <div class="cell-player">
              <img src="${esc(t.logo_url || "/static/assets/teams/csk.svg")}" alt="" style="object-fit:contain;">
              <div><strong>${esc(t.name)}</strong><div class="mono" style="font-size:11px;color:var(--gold-bright);">${esc(t.short_name)}</div></div>
            </div>
          </td>
          <td>${esc(t.city || "-")}</td>
          <td class="mono">₹${Number(t.purse_cr).toFixed(2)} Cr</td>
          <td><span class="badge ${t.is_active ? "badge-emerald" : "badge-slate"}">${t.is_active ? "Active" : "Inactive"}</span></td>
          <td>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn btn-ghost btn-sm" data-edit-team="${t.id}">Edit</button>
              <button type="button" class="btn btn-danger btn-sm" data-del-team="${t.id}">Delete</button>
            </div>
          </td>
        </tr>`
      )
      .join("");

    $("admTeamsBody").querySelectorAll("[data-edit-team]").forEach((btn) => {
      btn.addEventListener("click", () => editTeam(Number(btn.dataset.editTeam)));
    });
    $("admTeamsBody").querySelectorAll("[data-del-team]").forEach((btn) => {
      btn.addEventListener("click", () => deleteTeam(Number(btn.dataset.delTeam)));
    });
  }

  function editTeam(id) {
    const t = state.teams.find((x) => x.id === id);
    if (!t) return;
    $("teamEditId").value = t.id;
    $("teamFormTitle").textContent = `Edit ${t.short_name}`;
    $("btnTeamReset").classList.remove("hidden");
    $("teamName").value = t.name;
    $("teamShort").value = t.short_name;
    $("teamCity").value = t.city || "";
    $("teamPurse").value = t.purse_cr;
    $("teamPrimary").value = t.primary_color || "#d4a22f";
    $("teamLogoUrl").value = t.logo_url || "";
    $("teamLogoPreview").src = t.logo_url || "/static/assets/teams/csk.svg";
  }

  function resetTeamForm() {
    $("teamEditId").value = "";
    $("teamFormTitle").textContent = "Add Team";
    $("btnTeamReset").classList.add("hidden");
    $("teamForm").reset();
    $("teamPurse").value = "120";
    $("teamPrimary").value = "#d4a22f";
    $("teamLogoPreview").src = "/static/assets/teams/csk.svg";
  }

  async function deleteTeam(id) {
    if (!confirm("Remove this franchise?")) return;
    try {
      await api(`/api/admin/teams/${id}`, { method: "DELETE" });
      toast("Team updated", "sold");
      await loadAll();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderPlayers() {
    const q = ($("admPlayerSearch").value || "").trim().toLowerCase();
    const list = state.players.filter((p) => (!q ? true : p.name.toLowerCase().includes(q) || p.auction_set.toLowerCase().includes(q)));
    $("admPlayersBody").innerHTML = list
      .map((p) => {
        const st = p.stats || {};
        const statTxt = st.wickets ? `${st.matches || 0}M · ${st.runs || 0}R · ${st.wickets}W` : `${st.matches || 0}M · ${st.runs || 0}R · SR ${st.sr || 0}`;
        const roleTxt = p.role === "BOWL" ? `BOWL/${p.bowl_style}` : p.role;
        return `
          <tr>
            <td>
              <div class="cell-player">
                <img src="${esc(p.photo_url || "/static/assets/players/bat.svg")}" alt="">
                <div><strong>${esc(p.name)}</strong><div style="font-size:11px;color:var(--text-muted);">${esc(p.country)} · Rtg ${esc(p.rating)}</div></div>
              </div>
            </td>
            <td><span class="badge badge-slate">${esc(roleTxt)}</span></td>
            <td><span class="badge badge-gold">${esc(p.auction_set)}</span></td>
            <td class="mono">₹${Number(p.base_price_cr).toFixed(2)}</td>
            <td style="font-size:12px;color:var(--text-secondary);">${esc(statTxt)}</td>
            <td>
              <div style="display:flex;gap:6px;">
                <button type="button" class="btn btn-ghost btn-sm" data-edit-player="${p.id}">Edit</button>
                <button type="button" class="btn btn-danger btn-sm" data-del-player="${p.id}">Delete</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");

    $("admPlayersBody").querySelectorAll("[data-edit-player]").forEach((btn) => {
      btn.addEventListener("click", () => editPlayer(Number(btn.dataset.editPlayer)));
    });
    $("admPlayersBody").querySelectorAll("[data-del-player]").forEach((btn) => {
      btn.addEventListener("click", () => deletePlayer(Number(btn.dataset.delPlayer)));
    });
  }

  function editPlayer(id) {
    const p = state.players.find((x) => x.id === id);
    if (!p) return;
    $("playerEditId").value = p.id;
    $("playerFormTitle").textContent = `Edit ${p.name}`;
    $("btnPlayerReset").classList.remove("hidden");
    $("plName").value = p.name;
    $("plCountry").value = p.country;
    $("plLastTeam").value = p.last_year_team || "";
    $("plRole").value = p.role;
    $("plBowlStyle").value = p.bowl_style || "NA";
    $("plSet").value = p.auction_set;
    $("plBase").value = p.base_price_cr;
    $("plRating").value = p.rating || 80;
    $("plPhotoUrl").value = p.photo_url || "";
    $("plPhotoPreview").src = p.photo_url || "/static/assets/players/bat.svg";

    const st = p.stats || {};
    $("stMatches").value = st.matches || 0;
    $("stRuns").value = st.runs || 0;
    $("stAvg").value = st.avg || 0;
    $("stSr").value = st.sr || 0;
    $("stWickets").value = st.wickets || 0;
    $("stEcon").value = st.econ || 0;
    $("stBest").value = st.best || "-";
    $("stNote").value = st.note || "";
  }

  function resetPlayerForm() {
    $("playerEditId").value = "";
    $("playerFormTitle").textContent = "Add Player";
    $("btnPlayerReset").classList.add("hidden");
    $("playerForm").reset();
    $("plCountry").value = "India";
    $("plBase").value = "1.00";
    $("plRating").value = "82";
    $("stMatches").value = "14";
    $("stBest").value = "-";
    $("plPhotoPreview").src = "/static/assets/players/bat.svg";
  }

  async function deletePlayer(id) {
    if (!confirm("Remove this player from the pool?")) return;
    try {
      await api(`/api/admin/players/${id}`, { method: "DELETE" });
      toast("Player updated", "sold");
      await loadAll();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderSettings(s) {
    $("setMegaPurse").value = s.mega_purse_cr;
    $("setMiniPurse").value = s.mini_purse_cr;
    $("setMegaMax").value = s.mega_max_players;
    $("setMiniMax").value = s.mini_max_players;
    $("setDefaultTimer").value = s.default_timer_seconds;
  }

  function renderRooms() {
    $("admRoomsBody").innerHTML = state.rooms.length
      ? state.rooms
          .map(
            (r) => `
          <tr>
            <td class="mono" style="color:var(--gold-bright);">${esc(r.room_code)}</td>
            <td><strong>${esc(r.name)}</strong></td>
            <td>${esc(r.auction_type.toUpperCase())} · ${esc(r.max_players_per_team)} Max</td>
            <td>${r.humans} friends · ${r.bots} AI / ${r.team_count}</td>
            <td><span class="badge ${r.status === "live" ? "badge-emerald" : "badge-slate"}">${esc(r.status)}</span></td>
            <td><button type="button" class="btn btn-danger btn-sm" data-del-room="${r.id}">Delete</button></td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:24px;">No rooms created yet.</td></tr>`;

    $("admRoomsBody").querySelectorAll("[data-del-room]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Delete this room and its auction records?")) return;
        try {
          await api(`/api/admin/rooms/${btn.dataset.delRoom}`, { method: "DELETE" });
          toast("Room deleted", "info");
          await loadAll();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  function bindEvents() {
    document.querySelectorAll("[data-adm-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.admTab));
    });

    $("adminLoginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("admLoginErr").textContent = "";
      try {
        await api("/api/admin/login", {
          method: "POST",
          body: JSON.stringify({
            username: $("admUser").value.trim(),
            password: $("admPass").value,
          }),
        });
        $("admPass").value = "";
        showAuth(true);
        await loadAll();
      } catch (err) {
        $("admLoginErr").textContent = err.message;
      }
    });

    $("btnAdmLogout").addEventListener("click", async () => {
      await api("/api/admin/logout", { method: "POST" });
      showAuth(false);
    });

    // Team logo preview & upload
    $("teamLogoUrl").addEventListener("input", () => {
      if ($("teamLogoUrl").value.trim()) $("teamLogoPreview").src = $("teamLogoUrl").value.trim();
    });
    $("teamLogoFile").addEventListener("change", async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      try {
        const url = await uploadFile(f);
        $("teamLogoUrl").value = url;
        $("teamLogoPreview").src = url;
        toast("Logo uploaded", "sold");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btnTeamReset").addEventListener("click", resetTeamForm);
    $("teamForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = $("teamEditId").value;
      const body = {
        name: $("teamName").value.trim(),
        short_name: $("teamShort").value.trim().toUpperCase(),
        city: $("teamCity").value.trim(),
        purse_cr: Number($("teamPurse").value),
        primary_color: $("teamPrimary").value,
        secondary_color: "#0f172a",
        logo_url: $("teamLogoUrl").value.trim(),
        is_active: true,
      };
      try {
        await api(editId ? `/api/admin/teams/${editId}` : "/api/admin/teams", {
          method: editId ? "PUT" : "POST",
          body: JSON.stringify(body),
        });
        toast(editId ? "Team updated" : "Team added", "sold");
        resetTeamForm();
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btnApplyBulkPurse").addEventListener("click", async () => {
      const val = Number($("bulkPurseInput").value);
      try {
        await api("/api/admin/teams/bulk-purse", {
          method: "POST",
          body: JSON.stringify({ purse_cr: val }),
        });
        toast(`All team purses set to ₹${val} Cr`, "sold");
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Player photo preview & upload
    $("plPhotoUrl").addEventListener("input", () => {
      if ($("plPhotoUrl").value.trim()) $("plPhotoPreview").src = $("plPhotoUrl").value.trim();
    });
    $("plPhotoFile").addEventListener("change", async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      try {
        const url = await uploadFile(f);
        $("plPhotoUrl").value = url;
        $("plPhotoPreview").src = url;
        toast("Player photo uploaded", "sold");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btnPlayerReset").addEventListener("click", resetPlayerForm);
    $("playerForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = $("playerEditId").value;
      const body = {
        name: $("plName").value.trim(),
        country: $("plCountry").value.trim(),
        last_year_team: $("plLastTeam").value.trim(),
        role: $("plRole").value,
        bowl_style: $("plBowlStyle").value,
        auction_set: $("plSet").value,
        base_price_cr: Number($("plBase").value),
        rating: Number($("plRating").value) || 80,
        photo_url: $("plPhotoUrl").value.trim(),
        is_active: true,
        stats: {
          matches: Number($("stMatches").value) || 0,
          runs: Number($("stRuns").value) || 0,
          avg: Number($("stAvg").value) || 0,
          sr: Number($("stSr").value) || 0,
          wickets: Number($("stWickets").value) || 0,
          econ: Number($("stEcon").value) || 0,
          best: $("stBest").value.trim() || "-",
          note: $("stNote").value.trim(),
        },
      };
      try {
        await api(editId ? `/api/admin/players/${editId}` : "/api/admin/players", {
          method: editId ? "PUT" : "POST",
          body: JSON.stringify(body),
        });
        toast(editId ? "Player updated" : "Player added", "sold");
        resetPlayerForm();
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("admPlayerSearch").addEventListener("input", renderPlayers);

    $("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/admin/settings", {
          method: "PUT",
          body: JSON.stringify({
            mega_purse_cr: Number($("setMegaPurse").value),
            mini_purse_cr: Number($("setMiniPurse").value),
            mega_max_players: Number($("setMegaMax").value),
            mini_max_players: Number($("setMiniMax").value),
            default_timer_seconds: Number($("setDefaultTimer").value),
          }),
        });
        toast("Default auction rules saved", "sold");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btnRefreshRooms").addEventListener("click", loadAll);

    // ---- Bulk 50 Players Editor ----
    $("btnBulkAdd10").addEventListener("click", () => addBulkRows(10));
    $("btnBulk50Blank").addEventListener("click", () => {
      syncBulkFromDom();
      const need = Math.max(0, 50 - bulkRows.length);
      if (need === 0) return toast("Already at maximum 50 rows", "info");
      addBulkRows(need);
    });
    $("btnBulkLoadSample50").addEventListener("click", () => {
      bulkRows = buildSample50Players();
      renderBulkRows();
      toast("Loaded 50 ready IPL players! Edit or click Save All.", "sold");
    });
    $("btnBulkClear").addEventListener("click", () => {
      bulkRows = [];
      renderBulkRows();
    });
    $("btnParseCsv").addEventListener("click", parseBulkCsv);
    $("btnBulkSaveAll").addEventListener("click", saveBulkPlayers);
  }

  let bulkRows = [];

  function emptyBulkRow() {
    return {
      name: "", country: "India", role: "BAT", bowl_style: "NA", auction_set: "Bat",
      base_price_cr: 0.5, last_year_team: "", matches: 10, runs: 0, avg: 0, sr: 0,
      wickets: 0, econ: 0, best: "-", note: "", rating: 78,
    };
  }

  function addBulkRows(count) {
    syncBulkFromDom();
    for (let i = 0; i < count && bulkRows.length < 50; i++) {
      bulkRows.push(emptyBulkRow());
    }
    renderBulkRows();
  }

  function syncBulkFromDom() {
    const tbody = $("bulkPlayersBody");
    if (!tbody) return;
    tbody.querySelectorAll("tr[data-bidx]").forEach((tr) => {
      const idx = Number(tr.dataset.bidx);
      if (!bulkRows[idx]) return;
      const g = (cls) => {
        const el = tr.querySelector(`.${cls}`);
        return el ? el.value : "";
      };
      bulkRows[idx].name = g("bk-name").trim();
      bulkRows[idx].country = g("bk-country").trim() || "India";
      bulkRows[idx].role = g("bk-role");
      bulkRows[idx].bowl_style = g("bk-bowl");
      bulkRows[idx].auction_set = g("bk-set");
      bulkRows[idx].base_price_cr = Number(g("bk-base")) || 0.5;
      bulkRows[idx].last_year_team = g("bk-prev").trim();
      bulkRows[idx].matches = Number(g("bk-m")) || 0;
      bulkRows[idx].runs = Number(g("bk-r")) || 0;
      bulkRows[idx].sr = Number(g("bk-sr")) || 0;
      bulkRows[idx].wickets = Number(g("bk-w")) || 0;
      bulkRows[idx].econ = Number(g("bk-e")) || 0;
      bulkRows[idx].rating = Number(g("bk-rtg")) || 78;
    });
  }

  function renderBulkRows() {
    const tbody = $("bulkPlayersBody");
    $("bulkRowCounter").textContent = `${bulkRows.length} / 50 rows ready`;
    if (!bulkRows.length) {
      tbody.innerHTML = `<tr><td colspan="15" style="text-align:center;color:var(--text-muted);padding:20px;">Click <strong>+10 Rows</strong>, <strong>50 Blank Rows</strong>, or <strong>Load 50 Ready IPL Players</strong> to start.</td></tr>`;
      return;
    }
    tbody.innerHTML = bulkRows
      .map(
        (r, i) => `
        <tr data-bidx="${i}">
          <td class="mono" style="color:var(--text-muted);">${i + 1}</td>
          <td><input class="input bk-name" style="min-width:145px;padding:6px 8px;" value="${esc(r.name)}" placeholder="Player name"></td>
          <td><input class="input bk-country" style="min-width:95px;padding:6px 8px;" value="${esc(r.country)}"></td>
          <td>
            <select class="select bk-role" style="min-width:78px;padding:6px;">
              ${["BAT", "WK", "ALL", "BOWL"].map((v) => `<option value="${v}" ${r.role === v ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </td>
          <td>
            <select class="select bk-bowl" style="min-width:78px;padding:6px;">
              ${["NA", "FAST", "SPIN"].map((v) => `<option value="${v}" ${r.bowl_style === v ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </td>
          <td>
            <select class="select bk-set" style="min-width:96px;padding:6px;">
              ${["2Cr", "1.5Cr", "Bat", "WK", "All", "Fast", "Spin"].map((v) => `<option value="${v}" ${r.auction_set === v ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </td>
          <td><input type="number" step="0.05" min="0.1" class="input mono bk-base" style="width:74px;padding:6px;" value="${esc(r.base_price_cr)}"></td>
          <td><input class="input bk-prev" style="width:68px;padding:6px;" value="${esc(r.last_year_team)}" placeholder="RCB"></td>
          <td><input type="number" min="0" class="input mono bk-m" style="width:56px;padding:6px;" value="${esc(r.matches)}"></td>
          <td><input type="number" min="0" class="input mono bk-r" style="width:66px;padding:6px;" value="${esc(r.runs)}"></td>
          <td><input type="number" step="0.1" min="0" class="input mono bk-sr" style="width:68px;padding:6px;" value="${esc(r.sr)}"></td>
          <td><input type="number" min="0" class="input mono bk-w" style="width:56px;padding:6px;" value="${esc(r.wickets)}"></td>
          <td><input type="number" step="0.01" min="0" class="input mono bk-e" style="width:66px;padding:6px;" value="${esc(r.econ)}"></td>
          <td><input type="number" min="50" max="99" class="input mono bk-rtg" style="width:60px;padding:6px;" value="${esc(r.rating)}"></td>
          <td><button type="button" class="btn btn-danger btn-sm" data-bk-del="${i}" style="padding:4px 8px;">×</button></td>
        </tr>`
      )
      .join("");

    tbody.querySelectorAll("[data-bk-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncBulkFromDom();
        bulkRows.splice(Number(btn.dataset.bkDel), 1);
        renderBulkRows();
      });
    });
  }

  function parseBulkCsv() {
    const raw = ($("bulkCsvInput").value || "").trim();
    if (!raw) return toast("Paste CSV lines first", "error");
    const lines = raw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).slice(0, 50);
    bulkRows = lines.map((line) => {
      const c = line.split(",").map((x) => x.trim());
      return {
        name: c[0] || "",
        country: c[1] || "India",
        role: (c[2] || "BAT").toUpperCase(),
        bowl_style: (c[3] || "NA").toUpperCase(),
        auction_set: c[4] || "Bat",
        base_price_cr: Number(c[5]) || 0.5,
        last_year_team: c[6] || "",
        matches: Number(c[7]) || 0,
        runs: Number(c[8]) || 0,
        avg: Number(c[9]) || 0,
        sr: Number(c[10]) || 0,
        wickets: Number(c[11]) || 0,
        econ: Number(c[12]) || 0,
        best: c[13] || "-",
        note: c[14] || "",
        rating: 80,
      };
    });
    renderBulkRows();
    toast(`Parsed ${bulkRows.length} player row(s)`, "sold");
  }

  async function saveBulkPlayers() {
    syncBulkFromDom();
    const valid = bulkRows.filter((r) => r.name && r.name.trim().length >= 2);
    if (!valid.length) return toast("Add at least one player with a name", "error");
    if (valid.length > 50) return toast("Maximum 50 players per batch", "error");

    const payload = {
      players: valid.map((r) => ({
        name: r.name.trim(),
        country: r.country || "India",
        role: r.role,
        bowl_style: r.bowl_style,
        auction_set: r.auction_set,
        base_price_cr: Number(r.base_price_cr) || 0.5,
        rating: Number(r.rating) || 78,
        last_year_team: r.last_year_team || "",
        photo_url: "",
        is_active: true,
        stats: {
          matches: Number(r.matches) || 0,
          runs: Number(r.runs) || 0,
          avg: Number(r.avg) || 0,
          sr: Number(r.sr) || 0,
          wickets: Number(r.wickets) || 0,
          econ: Number(r.econ) || 0,
          best: r.best || "-",
          note: r.note || "",
        },
      })),
    };
    try {
      const res = await api("/api/admin/players/bulk", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast(`Added ${res.added_count} player(s) to the auction pool!`, "sold");
      bulkRows = [];
      $("bulkCsvInput").value = "";
      renderBulkRows();
      await loadAll();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function buildSample50Players() {
    const raw = [
      ["Shikhar Dhawan", "India", "BAT", "NA", "Bat", 1.5, "PBKS", 5, 152, 30.4, 125.6, 0, 0, 80],
      ["Ajinkya Rahane", "India", "BAT", "NA", "Bat", 1.0, "CSK", 13, 242, 20.2, 123.5, 0, 0, 79],
      ["Mayank Agarwal", "India", "BAT", "NA", "Bat", 1.0, "SRH", 4, 64, 16.0, 112.3, 0, 0, 76],
      ["Devdutt Padikkal", "India", "BAT", "NA", "Bat", 0.75, "LSG", 7, 38, 5.4, 71.7, 0, 0, 75],
      ["Prithvi Shaw", "India", "BAT", "NA", "Bat", 0.75, "DC", 8, 198, 24.8, 163.6, 0, 0, 79],
      ["Rajat Patidar", "India", "BAT", "NA", "Bat", 1.0, "RCB", 15, 395, 30.4, 177.1, 0, 0, 86],
      ["Shashank Singh", "India", "BAT", "NA", "Bat", 0.5, "PBKS", 14, 354, 44.3, 164.7, 0, 0, 84],
      ["Ashutosh Sharma", "India", "BAT", "NA", "Bat", 0.5, "PBKS", 11, 189, 27.0, 167.3, 0, 0, 80],
      ["Rahul Tripathi", "India", "BAT", "NA", "Bat", 0.75, "SRH", 6, 165, 27.5, 143.5, 0, 0, 80],
      ["Angkrish Raghuvanshi", "India", "BAT", "NA", "Bat", 0.3, "KKR", 10, 163, 23.3, 155.2, 0, 0, 77],
      ["Jake Fraser-McGurk", "Australia", "BAT", "NA", "Bat", 1.5, "DC", 9, 330, 36.7, 234.0, 0, 0, 86],
      ["Rovman Powell", "West Indies", "BAT", "FAST", "Bat", 1.0, "RR", 10, 103, 14.7, 151.5, 0, 0, 81],
      ["Tristan Stubbs", "South Africa", "WK", "NA", "WK", 1.5, "DC", 14, 378, 54.0, 190.9, 3, 7.5, 88],
      ["Jonny Bairstow", "England", "WK", "NA", "WK", 1.5, "PBKS", 11, 298, 29.8, 152.8, 0, 0, 84],
      ["Rahmanullah Gurbaz", "Afghanistan", "WK", "NA", "WK", 1.0, "KKR", 3, 62, 20.7, 140.9, 0, 0, 81],
      ["Devon Conway", "New Zealand", "WK", "NA", "WK", 1.5, "CSK", 16, 672, 51.7, 139.7, 0, 0, 87],
      ["Ryan Rickelton", "South Africa", "WK", "NA", "WK", 0.75, "SA20", 10, 530, 58.9, 173.8, 0, 0, 83],
      ["Abishek Porel", "India", "WK", "NA", "WK", 0.5, "DC", 14, 327, 32.7, 159.5, 0, 0, 81],
      ["Prabhsimran Singh", "India", "WK", "NA", "WK", 0.5, "PBKS", 14, 334, 23.9, 156.8, 0, 0, 80],
      ["Anuj Rawat", "India", "WK", "NA", "WK", 0.3, "RCB", 5, 98, 24.5, 127.3, 0, 0, 74],
      ["Rachin Ravindra", "New Zealand", "ALL", "SPIN", "All", 1.0, "CSK", 10, 222, 22.2, 160.9, 0, 0, 83],
      ["Daryl Mitchell", "New Zealand", "ALL", "FAST", "All", 1.0, "CSK", 13, 318, 28.9, 142.6, 1, 7.0, 83],
      ["Mitchell Marsh", "Australia", "ALL", "FAST", "All", 1.5, "DC", 4, 61, 15.3, 160.5, 1, 10.5, 84],
      ["Cameron Green", "Australia", "ALL", "FAST", "All", 1.5, "RCB", 13, 255, 31.9, 143.3, 10, 8.6, 86],
      ["Will Jacks", "England", "ALL", "SPIN", "All", 1.5, "RCB", 8, 230, 32.9, 175.6, 2, 10.5, 84],
      ["Moeen Ali", "England", "ALL", "SPIN", "All", 1.0, "CSK", 8, 128, 25.6, 130.6, 2, 8.8, 81],
      ["Shardul Thakur", "India", "ALL", "FAST", "All", 1.0, "CSK", 9, 21, 21.0, 123.5, 5, 9.8, 80],
      ["Krunal Pandya", "India", "ALL", "SPIN", "All", 1.0, "LSG", 14, 133, 33.3, 126.7, 6, 7.8, 82],
      ["Deepak Hooda", "India", "ALL", "SPIN", "All", 0.75, "LSG", 11, 145, 18.1, 138.1, 0, 0, 77],
      ["Shahbaz Ahmed", "India", "ALL", "SPIN", "All", 0.5, "SRH", 16, 215, 23.9, 130.3, 7, 9.9, 79],
      ["Rahul Tewatia", "India", "ALL", "SPIN", "All", 1.0, "GT", 12, 188, 26.9, 145.7, 0, 0, 82],
      ["Shahrukh Khan", "India", "ALL", "SPIN", "All", 0.75, "GT", 7, 127, 25.4, 169.3, 0, 0, 80],
      ["Josh Hazlewood", "Australia", "BOWL", "FAST", "Fast", 2.0, "RCB", 10, 0, 0, 0, 14, 8.1, 90],
      ["Lockie Ferguson", "New Zealand", "BOWL", "FAST", "Fast", 1.5, "RCB", 7, 1, 0, 0, 9, 10.6, 84],
      ["Anrich Nortje", "South Africa", "BOWL", "FAST", "Fast", 1.5, "DC", 6, 4, 0, 0, 7, 13.4, 84],
      ["Gerald Coetzee", "South Africa", "BOWL", "FAST", "Fast", 1.25, "MI", 10, 14, 0, 0, 13, 10.2, 84],
      ["Jofra Archer", "England", "BOWL", "FAST", "Fast", 2.0, "MI", 5, 1, 0, 0, 12, 8.5, 90],
      ["Marco Jansen", "South Africa", "BOWL", "FAST", "Fast", 1.25, "SRH", 3, 18, 0, 0, 1, 11.4, 83],
      ["Prasidh Krishna", "India", "BOWL", "FAST", "Fast", 1.25, "RR", 17, 0, 0, 0, 19, 8.3, 86],
      ["Mukesh Kumar", "India", "BOWL", "FAST", "Fast", 1.0, "DC", 10, 0, 0, 0, 17, 10.4, 84],
      ["Yash Dayal", "India", "BOWL", "FAST", "Fast", 1.0, "RCB", 14, 0, 0, 0, 15, 9.1, 84],
      ["Harshit Rana", "India", "BOWL", "FAST", "Fast", 1.0, "KKR", 13, 2, 0, 0, 19, 9.1, 86],
      ["Mohsin Khan", "India", "BOWL", "FAST", "Fast", 0.75, "LSG", 10, 2, 0, 0, 10, 10.1, 82],
      ["Umesh Yadav", "India", "BOWL", "FAST", "Fast", 0.75, "GT", 7, 2, 0, 0, 8, 10.0, 79],
      ["Adam Zampa", "Australia", "BOWL", "SPIN", "Spin", 1.5, "RR", 6, 10, 0, 0, 8, 8.5, 86],
      ["Mitchell Santner", "New Zealand", "BOWL", "SPIN", "Spin", 1.0, "CSK", 3, 14, 0, 0, 2, 7.2, 83],
      ["Keshav Maharaj", "South Africa", "BOWL", "SPIN", "Spin", 0.75, "RR", 2, 1, 0, 0, 2, 6.5, 81],
      ["Mujeeb Ur Rahman", "Afghanistan", "BOWL", "SPIN", "Spin", 1.0, "KKR", 0, 0, 0, 0, 0, 7.9, 82],
      ["Suyash Sharma", "India", "BOWL", "SPIN", "Spin", 0.5, "KKR", 2, 0, 0, 0, 0, 10.8, 77],
      ["Karn Sharma", "India", "BOWL", "SPIN", "Spin", 0.5, "RCB", 9, 24, 0, 0, 7, 10.6, 78],
    ];
    return raw.map((x) => ({
      name: x[0], country: x[1], role: x[2], bowl_style: x[3], auction_set: x[4],
      base_price_cr: x[5], last_year_team: x[6], matches: x[7], runs: x[8], avg: x[9],
      sr: x[10], wickets: x[11], econ: x[12], best: "-", note: "Added via 50-player pack", rating: x[13],
    }));
  }

  async function init() {
    bindEvents();
    renderBulkRows();
    try {
      const me = await api("/api/admin/me");
      if (me.authenticated) {
        showAuth(true);
        await loadAll();
      } else {
        showAuth(false);
      }
    } catch {
      showAuth(false);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
