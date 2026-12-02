(function (root) {
  const COLORS = {
    case: "#4ade80",
    lawyer: "#94a3b8",
    lawyer_plaintiff: "#38bdf8",
    lawyer_defendant: "#fb923c",
    lawyer_both: "#c084fc",
    firm: "#f87171"
  };
  const RADIUS = {case: 10, lawyer: 7, firm: 8};
  const NS = "http://www.w3.org/2000/svg";
  let session = null;

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, function (ch) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[ch];
    });
  }

  function nodeColor(node) {
    if (node.type === "lawyer") {
      if (node.side === "plaintiff") return COLORS.lawyer_plaintiff;
      if (node.side === "defendant") return COLORS.lawyer_defendant;
      if (node.side === "both") return COLORS.lawyer_both;
      return COLORS.lawyer;
    }
    return COLORS[node.type] || "#888";
  }

  function edgeColor(edge) {
    if (edge.label === "EMPLOYED_BY") return "#a78bfa";
    if (edge.side === "plaintiff") return "#38bdf8";
    if (edge.side === "defendant") return "#fb923c";
    return "#64748b";
  }

  function build(cases) {
    const nodes = [];
    const edges = [];
    const seenNodes = new Set();
    const seenEdges = new Set();
    function addNode(node) {
      if (seenNodes.has(node.id)) return;
      seenNodes.add(node.id);
      nodes.push(node);
    }
    function addEdge(edge) {
      const key = edge.source + "|" + edge.target + "|" + edge.label + "|" + (edge.side || "");
      if (seenEdges.has(key)) return;
      seenEdges.add(key);
      edges.push(edge);
    }
    (cases || []).forEach(function (row) {
      const caseId = "case:" + row.id;
      addNode({
        id: caseId,
        type: "case",
        label: row.title,
        status: String(row.status || "").toLowerCase(),
        nature_of_suit: row.nature_of_suit || "",
        docket: row.docket || "",
        court_id: row.court_label || ""
      });
      (row.lawyers || []).forEach(function (lawyer) {
        const lawyerId = "lawyer:" + lawyer.name;
        const existing = nodes.filter(function (node) { return node.id === lawyerId; })[0];
        if (!existing) {
          addNode({
            id: lawyerId,
            type: "lawyer",
            label: lawyer.name,
            side: lawyer.side || "",
            affiliation: lawyer.firm || ""
          });
        } else if (lawyer.side && existing.side && existing.side !== lawyer.side) {
          existing.side = "both";
        }
        addEdge({source: caseId, target: lawyerId, label: "CASE_ROLE", side: lawyer.side || ""});
        if (lawyer.firm) {
          const firmId = "firm:" + lawyer.firm;
          addNode({id: firmId, type: "firm", label: lawyer.firm, location: ""});
          addEdge({source: lawyerId, target: firmId, label: "EMPLOYED_BY", side: ""});
        }
      });
    });
    return {nodes: nodes, edges: edges};
  }

  function shell(graph) {
    const statuses = Array.from(new Set(graph.nodes.filter(function (node) {
      return node.type === "case" && node.status;
    }).map(function (node) { return node.status; }))).sort();
    const suits = Array.from(new Set(graph.nodes.filter(function (node) {
      return node.type === "case" && node.nature_of_suit;
    }).map(function (node) { return node.nature_of_suit; }))).sort();
    const counts = {
      cases: graph.nodes.filter(function (node) { return node.type === "case"; }).length,
      lawyers: graph.nodes.filter(function (node) { return node.type === "lawyer"; }).length,
      firms: graph.nodes.filter(function (node) { return node.type === "firm"; }).length
    };
    return '<div class="section-head"><span class="dot" style="background:#E0A72E"></span>' +
      '<span style="font:700 13px var(--sans)">Graph store — relationship network</span>' +
      '<span class="mono" style="font-size:11px;color:var(--ink-faint)">' +
      counts.cases + " cases · " + counts.lawyers + " lawyers · " + counts.firms + " firms</span>" +
      '<span class="actions">' +
      '<button type="button" class="btn quiet small" data-graph-export="json">Export Graph · JSON</button>' +
      '<button type="button" class="btn quiet small" data-graph-export="csv">Export Graph · CSV</button>' +
      "</span></div>" +
      '<p class="sub" style="margin-top:0">Attorneys and firms from the member cases in view, on each case\'s own docket. Checked rows replace that set.</p>' +
      '<div class="net"><div class="net-bar">' +
      '<input id="g-search" type="search" placeholder="Find case, lawyer, firm…" aria-label="Find in graph">' +
      '<label class="net-check">Status <select id="g-status"><option value="">All</option>' +
      statuses.map(function (status) { return '<option value="' + esc(status) + '">' + esc(status) + "</option>"; }).join("") +
      "</select></label>" +
      '<label class="net-check">Nature of suit <select id="g-nos"><option value="">All</option>' +
      suits.map(function (suit) { return '<option value="' + esc(suit) + '">' + esc(suit) + "</option>"; }).join("") +
      "</select></label>" +
      '<label class="net-check"><input type="checkbox" id="g-show-case" checked> Cases</label>' +
      '<label class="net-check"><input type="checkbox" id="g-show-lawyer" checked> Lawyers</label>' +
      '<label class="net-check"><input type="checkbox" id="g-show-firm" checked> Firms</label>' +
      '<button type="button" id="g-reset" class="btn quiet small" style="background:#22252b;color:#d4d4d8;border-color:#3a3d45">Reset view</button>' +
      '</div><div class="net-stage"><svg id="net" role="img" aria-label="Case lawyer firm network"></svg>' +
      '<div id="g-tooltip" class="net-tip"></div><div id="g-hits" class="net-hits"></div></div>' +
      '<div class="net-foot"><span><span class="dot" style="background:#4ade80"></span>Case</span>' +
      '<span><span class="dot" style="background:#38bdf8"></span>Plaintiff counsel</span>' +
      '<span><span class="dot" style="background:#fb923c"></span>Defense counsel</span>' +
      '<span><span class="dot" style="background:#c084fc"></span>Both sides</span>' +
      '<span><span class="dot" style="background:#f87171"></span>Firm</span>' +
      '<span style="margin-left:auto">Scroll to zoom · drag canvas to pan · drag nodes · click a case to focus it</span>' +
      '<span id="g-stats" class="mono" style="color:#a1a1aa"></span></div></div>';
  }

  function mount(host, cases) {
    const raw = build(cases);
    host.innerHTML = shell(raw);
    const token = {};
    const state = {
      token: token,
      svg: null,
      nodeById: null,
      camera: null,
      width: 1040,
      height: 620,
      draggingNode: null,
      panning: null,
      moved: false
    };
    session = state;
    const svg = host.querySelector("#net");
    state.svg = svg;
    const tooltip = host.querySelector("#g-tooltip");
    const hitsBox = host.querySelector("#g-hits");
    let width = 1040;
    let height = 620;
    const nodes = raw.nodes.map(function (node) {
      return Object.assign({}, node, {x: width / 2, y: height / 2, vx: 0, vy: 0, pinned: false});
    });
    const nodeById = {};
    nodes.forEach(function (node) { nodeById[node.id] = node; });
    state.nodeById = nodeById;
    const edges = raw.edges.filter(function (edge) {
      return nodeById[edge.source] && nodeById[edge.target];
    }).map(function (edge) {
      return {
        source: nodeById[edge.source],
        target: nodeById[edge.target],
        label: edge.label,
        side: edge.side || ""
      };
    });
    const camera = {x: 0, y: 0, k: 1};
    state.camera = camera;
    const filters = {q: "", status: "", nos: "", show: {case: true, lawyer: true, firm: true}};
    let focusId = null;
    let draggingNode = null;
    let panning = null;
    let moved = false;
    function syncDrag() {
      state.draggingNode = draggingNode;
      state.panning = panning;
      state.moved = moved;
      state.width = width;
      state.height = height;
    }

    function sizeSvg() {
      const rect = svg.getBoundingClientRect();
      width = Math.max(720, rect.width || 1040);
      height = 620;
      state.width = width;
      state.height = height;
      svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    }
    sizeSvg();

    (function seed() {
      const caseNodes = nodes.filter(function (node) { return node.type === "case"; });
      const ring = Math.min(width, height) * 0.42;
      caseNodes.forEach(function (node, index) {
        const angle = (index / Math.max(caseNodes.length, 1)) * Math.PI * 2 - Math.PI / 2;
        node.x = width / 2 + Math.cos(angle) * ring;
        node.y = height / 2 + Math.sin(angle) * ring;
        node.fx = node.x;
        node.fy = node.y;
        node.pinned = true;
      });
      const home = {};
      edges.forEach(function (edge) {
        if (edge.label !== "CASE_ROLE") return;
        const caseNode = edge.source.type === "case" ? edge.source : (edge.target.type === "case" ? edge.target : null);
        const other = caseNode === edge.source ? edge.target : edge.source;
        if (caseNode && other && !home[other.id]) home[other.id] = caseNode;
      });
      edges.forEach(function (edge) {
        if (edge.label !== "EMPLOYED_BY") return;
        const lawyer = edge.source.type === "lawyer" ? edge.source : null;
        const firm = edge.target.type === "firm" ? edge.target : null;
        if (lawyer && firm && home[lawyer.id] && !home[firm.id]) home[firm.id] = home[lawyer.id];
      });
      nodes.forEach(function (node) {
        if (node.type === "case") return;
        const anchor = home[node.id];
        const angle = Math.random() * Math.PI * 2;
        const radius = 55 + Math.random() * 90;
        if (anchor) {
          node.x = anchor.x + Math.cos(angle) * radius;
          node.y = anchor.y + Math.sin(angle) * radius;
        }
      });
    })();

    function hay(node) {
      return [node.label, node.id, node.type, node.status, node.nature_of_suit, node.court_id, node.docket, node.affiliation]
        .join(" ").toLowerCase();
    }
    function neighborsOf(id) {
      const set = new Set([id]);
      edges.forEach(function (edge) {
        if (edge.source.id === id) set.add(edge.target.id);
        if (edge.target.id === id) set.add(edge.source.id);
      });
      return set;
    }
    function casePasses(node) {
      if (node.type !== "case") return true;
      if (filters.status && (node.status || "") !== filters.status) return false;
      if (filters.nos && String(node.nature_of_suit || "") !== filters.nos) return false;
      return true;
    }
    function visibleIds() {
      const query = filters.q.trim().toLowerCase();
      const allowed = new Set();
      nodes.forEach(function (node) {
        if (!filters.show[node.type]) return;
        if (!casePasses(node)) return;
        if (query && hay(node).indexOf(query) === -1) return;
        allowed.add(node.id);
      });
      if (query || filters.status || filters.nos) {
        Array.from(allowed).forEach(function (id) {
          neighborsOf(id).forEach(function (near) {
            const node = nodeById[near];
            if (node && filters.show[node.type] && casePasses(node)) allowed.add(near);
          });
        });
      }
      return allowed;
    }
    function worldFromEvent(event) {
      const rect = svg.getBoundingClientRect();
      const sx = (event.clientX - rect.left) / rect.width * width;
      const sy = (event.clientY - rect.top) / rect.height * height;
      return {x: (sx - camera.x) / camera.k, y: (sy - camera.y) / camera.k};
    }
    function tick() {
      const visible = visibleIds();
      const live = nodes.filter(function (node) { return visible.has(node.id); });
      for (let i = 0; i < live.length; i++) {
        for (let j = i + 1; j < live.length; j++) {
          const a = live[i];
          const b = live[j];
          if (a.pinned && b.pinned) continue;
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          let dist2 = dx * dx + dy * dy || 0.01;
          const dist = Math.sqrt(dist2);
          let strength = a.type === "case" || b.type === "case" ? 2200 : (a.type === "firm" && b.type === "firm" ? 2400 : 700);
          let force = Math.min(strength / dist2, 14);
          dx /= dist;
          dy /= dist;
          if (!a.pinned) { a.vx += dx * force; a.vy += dy * force; }
          if (!b.pinned) { b.vx -= dx * force; b.vy -= dy * force; }
        }
      }
      edges.forEach(function (edge) {
        if (!visible.has(edge.source.id) || !visible.has(edge.target.id)) return;
        let dx = edge.target.x - edge.source.x;
        let dy = edge.target.y - edge.source.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
        const ideal = edge.label === "CASE_ROLE" ? 78 : 95;
        const stiffness = edge.label === "CASE_ROLE" ? 0.05 : 0.02;
        const force = (dist - ideal) * stiffness;
        dx /= dist;
        dy /= dist;
        if (!edge.source.pinned) { edge.source.vx += dx * force; edge.source.vy += dy * force; }
        if (!edge.target.pinned) { edge.target.vx -= dx * force; edge.target.vy -= dy * force; }
      });
      live.forEach(function (node) {
        if (node.pinned) {
          if (state.draggingNode !== node.id) {
            node.x = node.fx;
            node.y = node.fy;
          }
          node.vx = 0;
          node.vy = 0;
          return;
        }
        if (state.draggingNode === node.id) { node.vx = 0; node.vy = 0; return; }
        node.vx *= 0.78;
        node.vy *= 0.78;
        node.x += node.vx;
        node.y += node.vy;
      });
    }
    function paint() {
      if (session !== state) return;
      const visible = visibleIds();
      const neigh = focusId ? neighborsOf(focusId) : null;
      const group = document.createElementNS(NS, "g");
      group.setAttribute("transform", "translate(" + camera.x + "," + camera.y + ") scale(" + camera.k + ")");
      edges.forEach(function (edge) {
        if (!visible.has(edge.source.id) || !visible.has(edge.target.id)) return;
        const dim = neigh && !(neigh.has(edge.source.id) && neigh.has(edge.target.id));
        const line = document.createElementNS(NS, "line");
        line.setAttribute("x1", edge.source.x);
        line.setAttribute("y1", edge.source.y);
        line.setAttribute("x2", edge.target.x);
        line.setAttribute("y2", edge.target.y);
        line.setAttribute("stroke", edgeColor(edge));
        line.setAttribute("stroke-width", String((edge.label === "CASE_ROLE" ? 1.3 : 1) / camera.k));
        line.setAttribute("stroke-opacity", dim ? "0.08" : "0.55");
        if (edge.label !== "CASE_ROLE") line.setAttribute("stroke-dasharray", (4 / camera.k) + " " + (3 / camera.k));
        group.appendChild(line);
      });
      nodes.forEach(function (node) {
        if (!visible.has(node.id)) return;
        const dim = neigh && !neigh.has(node.id);
        const hit = filters.q && hay(node).indexOf(filters.q.trim().toLowerCase()) !== -1;
        const item = document.createElementNS(NS, "g");
        item.style.cursor = "grab";
        item.setAttribute("transform", "translate(" + node.x + "," + node.y + ")");
        const color = nodeColor(node);
        const glow = document.createElementNS(NS, "circle");
        glow.setAttribute("r", (RADIUS[node.type] || 7) + 4);
        glow.setAttribute("fill", color);
        glow.setAttribute("opacity", dim ? "0.03" : (hit || node.id === focusId ? "0.35" : "0.12"));
        const circle = document.createElementNS(NS, "circle");
        circle.setAttribute("r", RADIUS[node.type] || 7);
        circle.setAttribute("fill", color);
        circle.setAttribute("opacity", dim ? "0.18" : "1");
        circle.setAttribute("stroke", hit || node.id === focusId ? "#fff" : "rgba(0,0,0,.35)");
        circle.setAttribute("stroke-width", String((hit || node.id === focusId ? 2 : 1) / camera.k));
        item.appendChild(glow);
        item.appendChild(circle);
        if (camera.k > 0.85 || hit || node.id === focusId) {
          const label = document.createElementNS(NS, "text");
          label.setAttribute("text-anchor", "middle");
          label.setAttribute("y", (RADIUS[node.type] || 7) + 12);
          label.setAttribute("font-size", String(11 / Math.min(camera.k, 1.4)));
          label.setAttribute("fill", dim ? "#52525b" : "#e4e4e7");
          label.setAttribute("font-family", "ui-sans-serif,system-ui,sans-serif");
          const text = node.label || node.id;
          label.textContent = text.length > 28 ? text.slice(0, 27) + "…" : text;
          item.appendChild(label);
        }
        item.addEventListener("mousedown", function (event) {
          if (event.button !== 0 || session !== state) return;
          draggingNode = node.id;
          moved = false;
          syncDrag();
          event.stopPropagation();
          event.preventDefault();
        });
        item.addEventListener("mouseenter", function (event) {
          if (session !== state) return;
          const bits = ["<b>" + esc(node.label || node.id) + "</b>", '<span style="color:#a1a1aa">' + esc(node.type + (node.side ? " · " + node.side : "")) + "</span>"];
          if (node.type === "case") {
            if (node.status) bits.push("status: " + esc(node.status));
            if (node.nature_of_suit) bits.push("NoS: " + esc(node.nature_of_suit));
            if (node.docket) bits.push("docket: " + esc(node.docket));
          } else if (node.affiliation) {
            bits.push(esc(node.affiliation));
          }
          tooltip.innerHTML = bits.join("<br>");
          tooltip.style.display = "block";
          const hostRect = svg.parentElement.getBoundingClientRect();
          tooltip.style.left = (event.clientX - hostRect.left + 12) + "px";
          tooltip.style.top = (event.clientY - hostRect.top + 12) + "px";
          focusId = node.id;
        });
        item.addEventListener("mouseleave", function () {
          tooltip.style.display = "none";
          if (!state.draggingNode) focusId = null;
        });
        item.addEventListener("click", function () {
          if (state.moved || node.type !== "case") return;
          focusId = node.id;
          camera.k = Math.max(camera.k, 1.15);
          camera.x = width / 2 - node.x * camera.k;
          camera.y = height / 2 - node.y * camera.k;
        });
        group.appendChild(item);
      });
      svg.replaceChildren(group);
      const stats = host.querySelector("#g-stats");
      if (stats) {
        stats.textContent = visible.size + " nodes visible · " + edges.filter(function (edge) {
          return visible.has(edge.source.id) && visible.has(edge.target.id);
        }).length + " links";
      }
      const query = filters.q.trim().toLowerCase();
      const hits = query ? nodes.filter(function (node) {
        return filters.show[node.type] && casePasses(node) && hay(node).indexOf(query) !== -1;
      }).slice(0, 40) : [];
      if (query) {
        hitsBox.style.display = "block";
        hitsBox.innerHTML = '<div style="font:600 11px var(--sans);color:#a1a1aa;margin-bottom:6px">' + hits.length + " match" + (hits.length === 1 ? "" : "es") + "</div>" +
          (hits.map(function (hitNode) {
            return '<button type="button" data-id="' + esc(hitNode.id) + '" style="display:block;width:100%;text-align:left;margin:0 0 4px;padding:6px 8px;border-radius:4px;border:1px solid #2e3036;background:#18181b;color:#e4e4e7;cursor:pointer;font:12px var(--sans)"><span style="color:' + nodeColor(hitNode) + '">●</span> ' + esc(hitNode.label || hitNode.id) + "</button>";
          }).join("") || '<div style="color:#71717a">No matches</div>');
        hitsBox.querySelectorAll("button[data-id]").forEach(function (button) {
          button.addEventListener("click", function () {
            const node = nodeById[button.dataset.id];
            if (!node) return;
            focusId = node.id;
            camera.k = Math.max(camera.k, 1.2);
            camera.x = width / 2 - node.x * camera.k;
            camera.y = height / 2 - node.y * camera.k;
          });
        });
      } else {
        hitsBox.style.display = "none";
        hitsBox.innerHTML = "";
      }
    }
    function loop() {
      if (session !== state) return;
      tick();
      tick();
      paint();
      requestAnimationFrame(loop);
    }
    svg.addEventListener("mousedown", function (event) {
      if (event.button !== 0 || session !== state) return;
      panning = {sx: event.clientX, sy: event.clientY, cx: camera.x, cy: camera.y};
      moved = false;
      syncDrag();
      svg.style.cursor = "grabbing";
    });
    svg.addEventListener("wheel", function (event) {
      if (session !== state) return;
      event.preventDefault();
      const rect = svg.getBoundingClientRect();
      const sx = (event.clientX - rect.left) / rect.width * width;
      const sy = (event.clientY - rect.top) / rect.height * height;
      const before = {x: (sx - camera.x) / camera.k, y: (sy - camera.y) / camera.k};
      camera.k = Math.min(4, Math.max(0.25, camera.k * (event.deltaY < 0 ? 1.12 : 1 / 1.12)));
      camera.x = sx - before.x * camera.k;
      camera.y = sy - before.y * camera.k;
    }, {passive: false});
    host.querySelector("#g-search").addEventListener("input", function (event) {
      filters.q = event.target.value || "";
      focusId = null;
    });
    host.querySelector("#g-status").addEventListener("change", function (event) {
      filters.status = (event.target.value || "").toLowerCase();
    });
    host.querySelector("#g-nos").addEventListener("change", function (event) {
      filters.nos = event.target.value || "";
    });
    ["case", "lawyer", "firm"].forEach(function (type) {
      host.querySelector("#g-show-" + type).addEventListener("change", function (event) {
        filters.show[type] = event.target.checked;
      });
    });
    host.querySelector("#g-reset").addEventListener("click", function () {
      filters.q = "";
      filters.status = "";
      filters.nos = "";
      filters.show = {case: true, lawyer: true, firm: true};
      host.querySelector("#g-search").value = "";
      host.querySelector("#g-status").value = "";
      host.querySelector("#g-nos").value = "";
      ["case", "lawyer", "firm"].forEach(function (type) {
        host.querySelector("#g-show-" + type).checked = true;
      });
      focusId = null;
      camera.x = 0;
      camera.y = 0;
      camera.k = 1;
    });
    if (!root.__mdlGraphPointer) {
      window.addEventListener("mousemove", function (event) {
        const current = session;
        if (!current || !current.draggingNode && !current.panning) return;
        if (current.draggingNode) {
          const rect = current.svg.getBoundingClientRect();
          const sx = (event.clientX - rect.left) / rect.width * current.width;
          const sy = (event.clientY - rect.top) / rect.height * current.height;
          const node = current.nodeById[current.draggingNode];
          if (node) {
            node.x = (sx - current.camera.x) / current.camera.k;
            node.y = (sy - current.camera.y) / current.camera.k;
            node.vx = 0;
            node.vy = 0;
          }
          current.moved = true;
          return;
        }
        const dx = event.clientX - current.panning.sx;
        const dy = event.clientY - current.panning.sy;
        if (Math.abs(dx) + Math.abs(dy) > 3) current.moved = true;
        const rect = current.svg.getBoundingClientRect();
        current.camera.x = current.panning.cx + dx / rect.width * current.width;
        current.camera.y = current.panning.cy + dy / rect.height * current.height;
      });
      window.addEventListener("mouseup", function () {
        const current = session;
        if (!current) return;
        const node = current.draggingNode && current.nodeById[current.draggingNode];
        if (node && node.pinned) {
          node.fx = node.x;
          node.fy = node.y;
        }
        current.draggingNode = null;
        current.panning = null;
        if (current.svg) current.svg.style.cursor = "grab";
      });
      root.__mdlGraphPointer = true;
    }
    requestAnimationFrame(loop);
    return raw;
  }

  function toCsv(graph) {
    const rows = [["kind", "id", "type", "label", "status", "nature_of_suit", "side", "source", "target", "edge"]].concat(
      graph.nodes.map(function (node) {
        return ["node", node.id, node.type, node.label, node.status || "", node.nature_of_suit || "", node.side || "", "", "", ""];
      }),
      graph.edges.map(function (edge) {
        return ["edge", "", "", "", "", "", edge.side || "", edge.source, edge.target, edge.label];
      })
    );
    return rows.map(function (row) {
      return row.map(function (value) {
        const text = value == null ? "" : String(value);
        return /[",\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
      }).join(",");
    }).join("\r\n");
  }

  root.MdlGraph = {build: build, mount: mount, shell: shell, toCsv: toCsv};
})(window);
