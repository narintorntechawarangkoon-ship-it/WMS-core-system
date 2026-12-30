from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

THREE_JS_CDN = "https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js"
ORBIT_CONTROLS_CDN = "https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/controls/OrbitControls.js"


def build_asrs_3d_html(
    snapshot: Dict[str, Any],
    vx: float = 2.5,
    vy: float = 0.8,
    fork_sec: float = 6.0,
    playback_speed: float = 2.0,
) -> str:
    safe_snapshot = {
        "racks": list(snapshot.get("racks") or []),
        "io_stations": list(snapshot.get("io_stations") or []),
        "inventory": list(snapshot.get("inventory") or []),
        "active_missions": list(snapshot.get("active_missions") or []),
    }
    config = {
        "snapshot": safe_snapshot,
        "physics": {
            "vx": float(vx),
            "vy": float(vy),
            "forkSec": float(fork_sec),
            "playbackSpeed": float(playback_speed),
        },
    }
    encoded_config = json.dumps(config, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>WMS 3D AS/RS Digital Twin</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 100%;
      height: 100%;
      overflow: hidden;
      background: #0f172a;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: #f8fafc;
    }}
    #viewport {{
      position: relative;
      width: 100%;
      height: 620px;
      background: radial-gradient(circle at 30% 20%, #1e293b 0%, #0f172a 75%);
      border-radius: 10px;
      overflow: hidden;
      border: 1px solid #334155;
    }}
    canvas {{ display: block; width: 100%; height: 100%; }}
    .hud-panel {{
      position: absolute;
      background: rgba(15, 23, 42, 0.84);
      backdrop-filter: blur(6px);
      border: 1px solid rgba(148, 163, 184, 0.28);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 12px;
      line-height: 1.5;
      z-index: 10;
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
    }}
    #telemetry-hud {{
      top: 12px;
      left: 12px;
      min-width: 245px;
    }}
    #telemetry-hud .hud-title {{
      font-size: 12px;
      font-weight: 700;
      color: #38bdf8;
      letter-spacing: 0.4px;
      margin-bottom: 4px;
      text-transform: uppercase;
    }}
    .kv-row {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      border-bottom: 1px solid rgba(148, 163, 184, 0.14);
      padding: 2px 0;
    }}
    .kv-row:last-child {{ border-bottom: none; }}
    .kv-label {{ color: #94a3b8; }}
    .kv-val {{ color: #f8fafc; font-weight: 600; font-family: ui-monospace, SFMono-Regular, monospace; }}
    #camera-hud {{
      top: 12px;
      right: 12px;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      max-width: 340px;
      justify-content: flex-end;
    }}
    .hud-btn {{
      background: #1e293b;
      color: #e2e8f0;
      border: 1px solid #475569;
      border-radius: 6px;
      padding: 5px 9px;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .hud-btn:hover {{
      background: #334155;
      border-color: #38bdf8;
      color: #ffffff;
    }}
    .hud-btn.primary {{
      background: #0284c7;
      border-color: #38bdf8;
      color: #ffffff;
    }}
    .hud-btn.primary:hover {{
      background: #0369a1;
    }}
    #legend-hud {{
      bottom: 12px;
      right: 12px;
      min-width: 195px;
    }}
    .legend-item {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 3px;
    }}
    .swatch {{
      width: 11px;
      height: 11px;
      border-radius: 3px;
      display: inline-block;
      border: 1px solid rgba(255,255,255,0.25);
    }}
    #tooltip {{
      position: absolute;
      display: none;
      pointer-events: none;
      background: rgba(2, 6, 23, 0.94);
      border: 1px solid #38bdf8;
      border-radius: 6px;
      padding: 8px 10px;
      font-size: 12px;
      color: #f8fafc;
      z-index: 30;
      max-width: 280px;
      box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
    }}
    #fallback-banner {{
      display: none;
      position: absolute;
      inset: 0;
      background: #0f172a;
      color: #e2e8f0;
      z-index: 50;
      padding: 32px;
      flex-direction: column;
      justify-content: center;
      align-items: center;
      text-align: center;
      gap: 10px;
    }}
  </style>
</head>
<body>
  <div id="viewport">
    <div id="telemetry-hud" class="hud-panel">
      <div class="hud-title">AS/RS Crane Telemetry</div>
      <div class="kv-row"><span class="kv-label">Crane ID</span><span class="kv-val" id="tel-crane">CRANE-A-01</span></div>
      <div class="kv-row"><span class="kv-label">Active Mission</span><span class="kv-val" id="tel-mission">IDLE</span></div>
      <div class="kv-row"><span class="kv-label">Phase</span><span class="kv-val" id="tel-phase">STANDBY</span></div>
      <div class="kv-row"><span class="kv-label">Position (X/Y/Z)</span><span class="kv-val" id="tel-xyz">0.00 / 0.00 / 0.00 m</span></div>
      <div class="kv-row"><span class="kv-label">Cycle Time</span><span class="kv-val" id="tel-cycle">0.00 s</span></div>
    </div>

    <div id="camera-hud" class="hud-panel">
      <button class="hud-btn" id="btn-persp">Perspective</button>
      <button class="hud-btn" id="btn-side">Side View</button>
      <button class="hud-btn" id="btn-top">Top View</button>
      <button class="hud-btn" id="btn-reset">Reset Camera</button>
      <button class="hud-btn primary" id="btn-replay">Replay Animation</button>
    </div>

    <div id="legend-hud" class="hud-panel">
      <div style="font-weight:700;color:#cbd5e1;margin-bottom:3px;">Color Legend</div>
      <div class="legend-item"><span class="swatch" style="background:#22c55e;"></span><span>Normal Stock</span></div>
      <div class="legend-item"><span class="swatch" style="background:#eab308;"></span><span>Allocated (FEFO)</span></div>
      <div class="legend-item"><span class="swatch" style="background:#ef4444;"></span><span>Near-Expiry (&le;30d)</span></div>
      <div class="legend-item"><span class="swatch" style="background:#06b6d4;"></span><span>Active Mission Target</span></div>
    </div>

    <div id="tooltip"></div>

    <div id="fallback-banner">
      <h3 style="color:#38bdf8;">Three.js 3D Viewport Fallback</h3>
      <p>Unable to load Three.js CDN (offline or restricted network). Warehouse telemetry snapshot is still active.</p>
      <div id="fallback-summary" style="font-family:monospace;color:#94a3b8;margin-top:6px;"></div>
    </div>
  </div>

  <script id="asrs-config" type="application/json">{encoded_config}</script>
  <script src="{THREE_JS_CDN}"></script>
  <script src="{ORBIT_CONTROLS_CDN}"></script>
  <script>
    (function () {{
      const cfg = JSON.parse(document.getElementById("asrs-config").textContent);
      const snapshot = cfg.snapshot;
      const physics = cfg.physics;
      const container = document.getElementById("viewport");
      const fallbackBanner = document.getElementById("fallback-banner");
      const fallbackSummary = document.getElementById("fallback-summary");

      if (typeof THREE === "undefined") {{
        fallbackBanner.style.display = "flex";
        fallbackSummary.textContent =
          "Racks: " + snapshot.racks.length +
          " | Inventory Pallets: " + snapshot.inventory.length +
          " | Active Missions: " + snapshot.active_missions.length;
        return;
      }}

      const scene = new THREE.Scene();
      scene.background = new THREE.Color(0x0f172a);
      scene.fog = new THREE.FogExp2(0x0f172a, 0.014);

      const width = container.clientWidth || 960;
      const height = container.clientHeight || 620;
      const camera = new THREE.PerspectiveCamera(46, width / height, 0.1, 220);

      const renderer = new THREE.WebGLRenderer({{ antialias: true }});
      renderer.setSize(width, height);
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;
      container.appendChild(renderer.domElement);

      const controls = typeof THREE.OrbitControls !== "undefined"
        ? new THREE.OrbitControls(camera, renderer.domElement)
        : null;
      if (controls) {{
        controls.enableDamping = true;
        controls.dampingFactor = 0.08;
        controls.maxPolarAngle = Math.PI / 2 - 0.03;
      }}

      const ambientLight = new THREE.AmbientLight(0xdbeafe, 0.72);
      scene.add(ambientLight);

      const dirLight = new THREE.DirectionalLight(0xffffff, 0.95);
      dirLight.position.set(16, 24, 14);
      dirLight.castShadow = true;
      dirLight.shadow.mapSize.width = 1024;
      dirLight.shadow.mapSize.height = 1024;
      scene.add(dirLight);

      const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.35);
      rimLight.position.set(-12, 10, -10);
      scene.add(rimLight);

      let minX = 0, maxX = 10, maxY = 4.5, minZ = -2.5, maxZ = 2.5;
      snapshot.racks.forEach((r) => {{
        maxX = Math.max(maxX, r.x + 2.0);
        maxY = Math.max(maxY, r.y + 2.4);
        minZ = Math.min(minZ, r.z - 2.0);
        maxZ = Math.max(maxZ, r.z + 2.0);
      }});
      const centerX = (minX + maxX) * 0.45;
      const centerY = Math.max(1.5, maxY * 0.42);
      const centerZ = (minZ + maxZ) * 0.5;
      const span = Math.max(maxX - minX, maxZ - minZ, 12);

      const gridSize = Math.ceil(span * 2.4);
      const floorGeo = new THREE.PlaneGeometry(gridSize, gridSize);
      const floorMat = new THREE.MeshStandardMaterial({{ color: 0x111827, roughness: 0.92, metalness: 0.08 }});
      const floor = new THREE.Mesh(floorGeo, floorMat);
      floor.rotation.x = -Math.PI / 2;
      floor.position.set(centerX, -0.02, centerZ);
      floor.receiveShadow = true;
      scene.add(floor);

      const grid = new THREE.GridHelper(gridSize, Math.min(60, gridSize), 0x334155, 0x1e293b);
      grid.position.set(centerX, 0.0, centerZ);
      scene.add(grid);

      const interactables = [];

      function setCameraPreset(mode) {{
        if (mode === "side") {{
          camera.position.set(centerX, centerY + 1.2, centerZ + span * 1.15);
        }} else if (mode === "top") {{
          camera.position.set(centerX, span * 1.35, centerZ + 0.01);
        }} else {{
          camera.position.set(centerX - span * 0.55, centerY + span * 0.48, centerZ + span * 0.85);
        }}
        if (controls) {{
          controls.target.set(centerX, centerY * 0.7, centerZ);
          controls.update();
        }} else {{
          camera.lookAt(centerX, centerY * 0.7, centerZ);
        }}
      }}
      setCameraPreset("persp");

      const uprightMat = new THREE.MeshStandardMaterial({{ color: 0x1d4ed8, roughness: 0.45, metalness: 0.65 }});
      const beamMat = new THREE.MeshStandardMaterial({{ color: 0xf97316, roughness: 0.5, metalness: 0.45 }});
      const slotMat = new THREE.MeshBasicMaterial({{ color: 0x64748b, wireframe: true, transparent: true, opacity: 0.18 }});
      const conveyorMat = new THREE.MeshStandardMaterial({{ color: 0x334155, roughness: 0.7, metalness: 0.5 }});
      const rollerMat = new THREE.MeshStandardMaterial({{ color: 0x94a3b8, roughness: 0.3, metalness: 0.8 }});

      const ioBaseGeo = new THREE.BoxGeometry(1.4, 0.45, 2.2);
      const ioMesh = new THREE.Mesh(ioBaseGeo, conveyorMat);
      ioMesh.position.set(-0.35, 0.225, 0.0);
      ioMesh.castShadow = true;
      ioMesh.receiveShadow = true;
      ioMesh.userData = {{
        title: "I/O Conveyor Station",
        lines: snapshot.io_stations.length
          ? snapshot.io_stations.map((s) => s.location_type + ": " + s.code)
          : ["RECEIVING / STAGING I/O (x=0, y=0, z=0)"],
      }};
      scene.add(ioMesh);
      interactables.push(ioMesh);

      for (let r = -0.75; r <= 0.75; r += 0.3) {{
        const roller = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 1.35, 10), rollerMat);
        roller.rotation.z = Math.PI / 2;
        roller.position.set(-0.35, 0.47, r);
        scene.add(roller);
      }}

      const aisleMap = new Map();
      const uprightSet = new Set();
      const bayWidth = 1.25;
      const bayDepth = 1.05;
      const uprightGeo = new THREE.BoxGeometry(0.09, 1.8, 0.09);
      const beamGeo = new THREE.BoxGeometry(bayWidth + 0.16, 0.08, 0.08);
      const slotGeo = new THREE.BoxGeometry(bayWidth, 1.35, bayDepth);

      snapshot.racks.forEach((rack) => {{
        const cid = rack.crane_id || "CRANE-A-01";
        if (!aisleMap.has(cid)) {{
          aisleMap.set(cid, {{ minX: 0, maxX: rack.x, maxY: rack.y + 1.8, zSum: 0, count: 0 }});
        }}
        const st = aisleMap.get(cid);
        st.maxX = Math.max(st.maxX, rack.x);
        st.maxY = Math.max(st.maxY, rack.y + 1.8);
        st.zSum += rack.z;
        st.count += 1;

        const frontBeam = new THREE.Mesh(beamGeo, beamMat);
        frontBeam.position.set(rack.x, rack.y + 0.06, rack.z - bayDepth * 0.45);
        scene.add(frontBeam);

        const backBeam = new THREE.Mesh(beamGeo, beamMat);
        backBeam.position.set(rack.x, rack.y + 0.06, rack.z + bayDepth * 0.45);
        scene.add(backBeam);

        [-bayWidth * 0.52, bayWidth * 0.52].forEach((dx) => {{
          [-bayDepth * 0.45, bayDepth * 0.45].forEach((dz) => {{
            const ux = (rack.x + dx).toFixed(2);
            const uy = (rack.y + 0.9).toFixed(2);
            const uz = (rack.z + dz).toFixed(2);
            const key = ux + "|" + uy + "|" + uz;
            if (!uprightSet.has(key)) {{
              uprightSet.add(key);
              const post = new THREE.Mesh(uprightGeo, uprightMat);
              post.position.set(parseFloat(ux), parseFloat(uy), parseFloat(uz));
              scene.add(post);
            }}
          }});
        }});

        const slotMesh = new THREE.Mesh(slotGeo, slotMat);
        slotMesh.position.set(rack.x, rack.y + 0.78, rack.z);
        slotMesh.userData = {{
          title: "Bin " + rack.code,
          lines: [
            "Crane: " + cid,
            "Coord: (" + rack.x + ", " + rack.y + ", " + rack.z + ") m",
            "Capacity: " + rack.max_weight_kg + " kg / " + rack.max_volume_m3 + " m3",
            "Status: " + (rack.is_active ? "ACTIVE" : "INACTIVE"),
          ],
        }};
        scene.add(slotMesh);
        interactables.push(slotMesh);
      }});

      const statusPalette = {{
        NORMAL: 0x22c55e,
        ALLOCATED: 0xeab308,
        NEAR_EXPIRY: 0xef4444,
      }};

      const invByLoc = new Map();
      snapshot.inventory.forEach((inv) => {{
        const key = inv.location_code;
        if (!invByLoc.has(key)) invByLoc.set(key, []);
        invByLoc.get(key).push(inv);
      }});

      const palletGeo = new THREE.BoxGeometry(0.96, 0.12, 0.86);
      const palletMat = new THREE.MeshStandardMaterial({{ color: 0xb45309, roughness: 0.85 }});
      const boxGeo = new THREE.BoxGeometry(0.86, 0.76, 0.76);

      invByLoc.forEach((items, locCode) => {{
        const primary = items[0];
        let colorHex = statusPalette.NORMAL;
        if (items.some((i) => i.status_color === "NEAR_EXPIRY")) colorHex = statusPalette.NEAR_EXPIRY;
        else if (items.some((i) => i.status_color === "ALLOCATED")) colorHex = statusPalette.ALLOCATED;

        const baseX = primary.location_type === "STORAGE" ? primary.x : -0.35;
        const baseY = primary.location_type === "STORAGE" ? primary.y + 0.12 : 0.48;
        const baseZ = primary.location_type === "STORAGE" ? primary.z : (primary.location_type === "RECEIVING" ? -0.55 : 0.55);

        const pallet = new THREE.Mesh(palletGeo, palletMat);
        pallet.position.set(baseX, baseY + 0.06, baseZ);
        scene.add(pallet);

        const boxMat = new THREE.MeshStandardMaterial({{
          color: colorHex,
          roughness: 0.42,
          metalness: 0.15,
        }});
        const box = new THREE.Mesh(boxGeo, boxMat);
        box.position.set(baseX, baseY + 0.5, baseZ);
        box.castShadow = true;
        box.receiveShadow = true;
        box.userData = {{
          title: locCode + " (" + primary.location_type + ")",
          lines: items.map(
            (it) =>
              it.sku + " | Lot " + it.lot_no +
              " | Qty " + it.qty_on_hand +
              " (Alloc " + it.qty_allocated + ")" +
              (it.expiry_date ? " | EXP " + it.expiry_date : "")
          ),
        }};
        scene.add(box);
        interactables.push(box);
      }});

      const activeInTransit = snapshot.active_missions.find((m) => m.status === "IN_TRANSIT") || null;
      const targetHighlights = [];
      snapshot.active_missions.forEach((msn) => {{
        const isRunning = msn.status === "IN_TRANSIT";
        const hlGeo = new THREE.BoxGeometry(1.18, 1.18, 1.02);
        const hlMat = new THREE.MeshBasicMaterial({{
          color: 0x06b6d4,
          transparent: true,
          opacity: isRunning ? 0.32 : 0.16,
        }});
        const hl = new THREE.Mesh(hlGeo, hlMat);
        hl.position.set(msn.to_x, msn.to_y + 0.65, msn.to_z);
        hl.userData = {{
          title: "Mission Target: " + msn.mission_no,
          lines: [
            "Type: " + msn.mission_type + " (" + msn.status + ")",
            "SKU: " + msn.sku + " x" + msn.qty,
            msn.from_location_code + " -> " + msn.to_location_code,
          ],
        }};
        scene.add(hl);
        targetHighlights.push(hl);
      }});

      if (aisleMap.size === 0) {{
        aisleMap.set("CRANE-A-01", {{ minX: 0, maxX: 8, maxY: 4.0, zSum: 0, count: 1 }});
      }}

      const cranes = new Map();
      const railMat = new THREE.MeshStandardMaterial({{ color: 0x64748b, metalness: 0.85, roughness: 0.25 }});
      const mastMat = new THREE.MeshStandardMaterial({{ color: 0xf59e0b, metalness: 0.55, roughness: 0.35 }});
      const carriageMat = new THREE.MeshStandardMaterial({{ color: 0x38bdf8, metalness: 0.5, roughness: 0.3 }});
      const forkMat = new THREE.MeshStandardMaterial({{ color: 0xe2e8f0, metalness: 0.7, roughness: 0.25 }});
      const carriedBoxMat = new THREE.MeshStandardMaterial({{
        color: 0x06b6d4,
        emissive: 0x0891b2,
        emissiveIntensity: 0.35,
        roughness: 0.35,
      }});

      aisleMap.forEach((info, craneId) => {{
        const aisleZ = info.count > 0 ? Math.round((info.zSum / info.count) * 10) / 10 : 0.0;
        const railLen = Math.max(8, info.maxX + 2.5);
        const rail = new THREE.Mesh(new THREE.BoxGeometry(railLen, 0.1, 0.36), railMat);
        rail.position.set(railLen * 0.5 - 1.0, 0.05, aisleZ);
        scene.add(rail);

        const craneGroup = new THREE.Group();
        craneGroup.position.set(0.0, 0.0, aisleZ);

        const baseBogie = new THREE.Mesh(new THREE.BoxGeometry(0.9, 0.28, 0.72), mastMat);
        baseBogie.position.set(0, 0.24, 0);
        craneGroup.add(baseBogie);

        const mastHeight = Math.max(3.8, info.maxY + 0.9);
        const mast = new THREE.Mesh(new THREE.BoxGeometry(0.26, mastHeight, 0.26), mastMat);
        mast.position.set(0, mastHeight * 0.5 + 0.2, 0);
        mast.castShadow = true;
        craneGroup.add(mast);

        const beaconMat = new THREE.MeshBasicMaterial({{ color: 0x38bdf8 }});
        const beacon = new THREE.Mesh(new THREE.SphereGeometry(0.16, 14, 14), beaconMat);
        beacon.position.set(0, mastHeight + 0.36, 0);
        craneGroup.add(beacon);

        const carriageGroup = new THREE.Group();
        carriageGroup.position.set(0, 0.35, 0);
        const carriageBody = new THREE.Mesh(new THREE.BoxGeometry(0.75, 0.22, 0.72), carriageMat);
        carriageGroup.add(carriageBody);

        const forkGroup = new THREE.Group();
        const forkPlate = new THREE.Mesh(new THREE.BoxGeometry(0.68, 0.08, 0.85), forkMat);
        forkPlate.position.set(0, 0.14, 0);
        forkGroup.add(forkPlate);

        const carriedBox = new THREE.Mesh(new THREE.BoxGeometry(0.76, 0.64, 0.68), carriedBoxMat);
        carriedBox.position.set(0, 0.52, 0);
        carriedBox.visible = false;
        forkGroup.add(carriedBox);

        carriageGroup.add(forkGroup);
        craneGroup.add(carriageGroup);
        scene.add(craneGroup);

        cranes.set(craneId, {{
          craneId,
          aisleZ,
          group: craneGroup,
          carriage: carriageGroup,
          fork: forkGroup,
          carriedBox,
          beaconMat,
        }});
      }});

      const telCrane = document.getElementById("tel-crane");
      const telMission = document.getElementById("tel-mission");
      const telPhase = document.getElementById("tel-phase");
      const telXyz = document.getElementById("tel-xyz");
      const telCycle = document.getElementById("tel-cycle");

      let animElapsed = 0;

      function updateTelemetry(craneId, missionLabel, phaseLabel, x, y, z, cycleSec) {{
        telCrane.textContent = craneId;
        telMission.textContent = missionLabel;
        telPhase.textContent = phaseLabel;
        telXyz.textContent = x.toFixed(2) + " / " + y.toFixed(2) + " / " + z.toFixed(2) + " m";
        telCycle.textContent = cycleSec.toFixed(2) + " s (" + physics.playbackSpeed + "x)";
      }}

      function stepMissionAnimation(dt) {{
        if (!activeInTransit) {{
          const firstCrane = cranes.values().next().value;
          if (firstCrane) {{
            updateTelemetry(firstCrane.craneId, "IDLE", "STANDBY", 0, 0, firstCrane.aisleZ, 0);
          }}
          return;
        }}

        const crane = cranes.get(activeInTransit.crane_id) || cranes.values().next().value;
        if (!crane) return;

        const vx = Math.max(0.1, physics.vx || 2.5);
        const vy = Math.max(0.1, physics.vy || 0.8);
        const forkHalf = Math.max(0.4, (physics.forkSec || 6.0) * 0.5);
        const speedMult = Math.max(0.25, physics.playbackSpeed || 2.0);

        const homeX = 0.0;
        const homeY = 0.0;
        const fx = activeInTransit.from_x;
        const fy = activeInTransit.from_y;
        const fzRel = activeInTransit.from_z - crane.aisleZ;
        const tx = activeInTransit.to_x;
        const ty = activeInTransit.to_y;
        const tzRel = activeInTransit.to_z - crane.aisleZ;

        const t1 = Math.max(0.3, Math.max(Math.abs(fx - homeX) / vx, Math.abs(fy - homeY) / vy));
        const t2 = forkHalf;
        const t3 = Math.max(0.4, Math.max(Math.abs(tx - fx) / vx, Math.abs(ty - fy) / vy));
        const t4 = forkHalf;
        const holdDone = 1.6;
        const total = t1 + t2 + t3 + t4 + holdDone;

        animElapsed = (animElapsed + dt * speedMult) % total;

        let curX = homeX;
        let curY = homeY;
        let curForkZ = 0.0;
        let phase = "1. TRAVEL_TO_SOURCE";
        let carrying = false;
        let beaconColor = 0x38bdf8;

        if (animElapsed < t1) {{
          const p = animElapsed / t1;
          curX = homeX + (fx - homeX) * p;
          curY = homeY + (fy - homeY) * p;
          phase = "1. TRAVEL_TO_SOURCE";
        }} else if (animElapsed < t1 + t2) {{
          const p = (animElapsed - t1) / t2;
          curX = fx;
          curY = fy;
          const extend = p < 0.5 ? p * 2.0 : (1.0 - p) * 2.0;
          curForkZ = fzRel * extend;
          carrying = p >= 0.5;
          beaconColor = 0xf59e0b;
          phase = "2. FORK_PICK";
        }} else if (animElapsed < t1 + t2 + t3) {{
          const p = (animElapsed - t1 - t2) / t3;
          curX = fx + (tx - fx) * p;
          curY = fy + (ty - fy) * p;
          carrying = true;
          beaconColor = 0x06b6d4;
          phase = "3. TRAVEL_TO_TARGET";
        }} else if (animElapsed < t1 + t2 + t3 + t4) {{
          const p = (animElapsed - t1 - t2 - t3) / t4;
          curX = tx;
          curY = ty;
          const extend = p < 0.5 ? p * 2.0 : (1.0 - p) * 2.0;
          curForkZ = tzRel * extend;
          carrying = p < 0.5;
          beaconColor = 0x22c55e;
          phase = "4. FORK_PLACE";
        }} else {{
          curX = tx;
          curY = ty;
          curForkZ = 0.0;
          carrying = false;
          beaconColor = 0x22c55e;
          phase = "READY_TO_COMMIT";
        }}

        crane.group.position.x = curX;
        crane.carriage.position.y = curY + 0.35;
        crane.fork.position.z = curForkZ;
        crane.carriedBox.visible = carrying;
        crane.beaconMat.color.setHex(beaconColor);

        updateTelemetry(
          crane.craneId,
          activeInTransit.mission_no + " (" + activeInTransit.mission_type + ")",
          phase,
          curX,
          curY,
          crane.aisleZ + curForkZ,
          activeInTransit.estimated_cycle_sec || (t3 + forkHalf * 2)
        );
      }}

      const raycaster = new THREE.Raycaster();
      const mouse = new THREE.Vector2();
      const tooltip = document.getElementById("tooltip");

      renderer.domElement.addEventListener("mousemove", (evt) => {{
        const rect = renderer.domElement.getBoundingClientRect();
        mouse.x = ((evt.clientX - rect.left) / rect.width) * 2 - 1;
        mouse.y = -((evt.clientY - rect.top) / rect.height) * 2 + 1;
        raycaster.setFromCamera(mouse, camera);
        const hits = raycaster.intersectObjects(interactables, false);
        if (hits.length > 0 && hits[0].object.userData && hits[0].object.userData.title) {{
          const info = hits[0].object.userData;
          tooltip.innerHTML =
            "<div style='font-weight:700;color:#38bdf8;margin-bottom:3px;'>" +
            info.title +
            "</div>" +
            info.lines.map((l) => "<div>" + l + "</div>").join("");
          tooltip.style.display = "block";
          tooltip.style.left = Math.min(rect.width - 270, Math.max(10, evt.clientX - rect.left + 14)) + "px";
          tooltip.style.top = Math.min(rect.height - 95, Math.max(10, evt.clientY - rect.top + 14)) + "px";
        }} else {{
          tooltip.style.display = "none";
        }}
      }});

      renderer.domElement.addEventListener("mouseleave", () => {{
        tooltip.style.display = "none";
      }});

      document.getElementById("btn-persp").addEventListener("click", () => setCameraPreset("persp"));
      document.getElementById("btn-side").addEventListener("click", () => setCameraPreset("side"));
      document.getElementById("btn-top").addEventListener("click", () => setCameraPreset("top"));
      document.getElementById("btn-reset").addEventListener("click", () => setCameraPreset("persp"));
      document.getElementById("btn-replay").addEventListener("click", () => {{
        animElapsed = 0;
      }});

      window.addEventListener("resize", () => {{
        const w = container.clientWidth || 960;
        const h = container.clientHeight || 620;
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }});

      const clock = new THREE.Clock();
      function animate() {{
        requestAnimationFrame(animate);
        const dt = Math.min(clock.getDelta(), 0.1);
        const pulse = 0.2 + 0.15 * Math.sin(clock.elapsedTime * 4.0);
        targetHighlights.forEach((hl) => {{
          hl.material.opacity = pulse;
        }});
        stepMissionAnimation(dt);
        if (controls) controls.update();
        renderer.render(scene, camera);
      }}
      animate();
    }})();
  </script>
</body>
</html>
"""


def render_asrs_3d_scene(
    snapshot: Dict[str, Any],
    *,
    vx: float = 2.5,
    vy: float = 0.8,
    fork_sec: float = 6.0,
    playback_speed: float = 2.0,
    height: int = 640,
) -> None:
    import streamlit.components.v1 as components

    html_doc = build_asrs_3d_html(
        snapshot,
        vx=vx,
        vy=vy,
        fork_sec=fork_sec,
        playback_speed=playback_speed,
    )
    components.html(html_doc, height=height, scrolling=False)
