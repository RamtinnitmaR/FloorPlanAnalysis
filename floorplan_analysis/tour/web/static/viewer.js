/* The tour viewer. No library and no build step: a tour is one photograph drawn
   on the inside of a sphere, which is thirty lines of shader, and the smallest
   3D library costs more to download than the photograph does.

     var tour = FpaTour.mount(element, payload, options);

   `payload` is what `/v/<id>/tour.json` returns. Angles follow `tour/model.py`:
   yaw is measured in the photograph, bearing on the plan, and a scene's
   `heading` joins the two. */
(function () {
  'use strict';

  var RAD = Math.PI / 180;
  var DEG = 180 / Math.PI;
  var DRAG_THRESHOLD = 7;
  var KEPT_TEXTURES = 4;
  var ARRIVE_PITCH = -6;    // as `Scene.start_pitch`

  var VERTEX =
    'attribute vec2 at; varying vec2 p;' +
    'void main() { p = at; gl_Position = vec4(at, 0.0, 1.0); }';

  /* One full-screen triangle; every pixel works out which way it looks and
     reads the photograph there. Two photographs, because walking through a door
     is a fade between them with each one still being looked around in. */
  var FRAGMENT =
    'precision highp float; varying vec2 p;' +
    'uniform sampler2D a, b; uniform float blend;' +
    'uniform vec3 va, vb; uniform float aspect;' +
    'vec3 look(sampler2D photo, vec3 v) {' +
    '  vec3 d = normalize(vec3(p.x * aspect * v.z, p.y * v.z, 1.0));' +
    '  float c = cos(v.y), s = sin(v.y);' +
    '  vec3 r = vec3(d.x, d.y * c + d.z * s, d.z * c - d.y * s);' +
    '  float yaw = atan(r.x, r.z) + v.x;' +
    '  float pitch = asin(clamp(r.y, -1.0, 1.0));' +
    '  return texture2D(photo, vec2(fract(yaw / 6.2831853 + 0.5), 0.5 - pitch / 3.1415927)).rgb;' +
    '}' +
    'void main() {' +
    '  vec3 c = blend < 1.0 ? look(a, va) : vec3(0.0);' +
    '  if (blend > 0.0) c = mix(c, look(b, vb), blend);' +
    '  gl_FragColor = vec4(c, 1.0);' +
    '}';

  var ICONS = {
    play: '<path d="M8 5.5v13l11-6.5z" fill="currentColor"/>',
    pause: '<path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" fill="currentColor"/>',
    full: '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    link: '<path d="M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.700-5.700l-1.500 1.500M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.700 5.700l1.500-1.500"/>',
    phone: '<rect x="8" y="3" width="8" height="18" rx="2"/><path d="M4 9c-1 2-1 4 0 6M20 9c1 2 1 4 0 6"/>',
    photos: '<rect x="3" y="7" width="14" height="13" rx="2"/><path d="M7 4h12a2 2 0 0 1 2 2v10M3 17l4-4 4 4 2-2 4 3"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    back: '<path d="M15 5l-7 7 7 7"/>',
    next: '<path d="M9 5l7 7-7 7"/>',
    info: '<path d="M12 11v6"/><path d="M12 7.2v.1"/>',
    plan: '<path d="M4 4h16v16H4zM12 4v6M4 13h6M14 13h6M12 17v3"/>'
  };

  function wrap(deg) { return ((deg + 180) % 360 + 360) % 360 - 180; }
  function clamp(v, lo, hi) { return Math.min(Math.max(v, lo), hi); }
  function ease(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }
  function fa(value) {
    return String(value).replace(/\d/g, function (d) { return '۰۱۲۳۴۵۶۷۸۹'[d]; })
      .replace('.', '٫');
  }

  function el(tag, cls, parent, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    if (parent) parent.appendChild(node);
    return node;
  }

  function button(cls, parent, label, icon) {
    var node = el('button', cls, parent);
    node.type = 'button';
    node.title = label;
    node.setAttribute('aria-label', label);
    if (icon) setIcon(node, icon);
    return node;
  }

  function setIcon(node, icon) {
    node.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + ICONS[icon] + '</svg>';
  }

  function mount(root, tour, options) {
    options = options || {};
    var editing = !!options.edit;
    var embedded = window.parent !== window;
    var calm = window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    var scenes = {};
    tour.scenes.forEach(function (s) { scenes[s.id] = s; });

    root.classList.add('ft');
    root.classList.toggle('ft-editing', editing);
    root.setAttribute('dir', 'rtl');
    root.setAttribute('lang', 'fa');
    root.innerHTML = '';

    var stage = el('div', 'ft-stage', root);
    var canvas = el('canvas', 'ft-canvas', stage);
    canvas.tabIndex = 0;
    canvas.setAttribute('role', 'application');
    var marks = el('div', 'ft-marks', stage);
    var top = el('div', 'ft-top', root);
    var heading = el('div', 'ft-heading', top);
    if (!editing) el('p', 'ft-title', heading, tour.title);
    var roomName = el('p', 'ft-room', heading);
    roomName.setAttribute('aria-live', 'polite');
    var shotsButton = el('button', 'ft-shots', heading);
    shotsButton.type = 'button';
    shotsButton.hidden = true;
    shotsButton.addEventListener('click', function () { openGallery(picturesOf(current.id)[0]); });
    var tools = el('div', 'ft-tools', top);
    var status = el('p', 'ft-status', root);
    status.setAttribute('role', 'status');
    status.hidden = true;
    if (editing) el('div', 'ft-cross', stage);

    /* --- state ------------------------------------------------------------- */

    var gl = null, program = null, where = {}, maxTexture = 4096;
    var textures = {};      // url -> {texture, used}
    var current = null;     // the scene being looked at
    var view = { yaw: 0, pitch: 0, zoom: 1 };
    var shown = { a: null, b: null };
    var walk = null;        // the transition under way
    var spin = { yaw: 0, pitch: 0 };
    var dirty = true, dead = false, frame = 0;
    var width = 1, height = 1;
    var listeners = [];
    var entered = 0;
    var ticket = 0;         // the newest goTo wins, however slow the older one was

    function tell(event, detail) {
      detail = detail || {};
      detail.event = event;
      listeners.forEach(function (fn) { fn(detail); });
      if (embedded && !editing) {
        detail.type = 'fpa:tour';
        window.parent.postMessage(detail, '*');
      }
    }

    function describe(scene) {
      return { scene: scene.id, room: scene.room, name: scene.name };
    }

    var statusTimer = 0;
    function say(text, forMs) {
      clearTimeout(statusTimer);
      status.textContent = text || '';
      status.hidden = !text;
      if (text && forMs) statusTimer = setTimeout(function () { say(''); }, forMs);
    }

    /* --- drawing ----------------------------------------------------------- */

    function compile(kind, source) {
      var shader = gl.createShader(kind);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost())
        throw new Error(gl.getShaderInfoLog(shader));
      return shader;
    }

    function startGl() {
      gl = canvas.getContext('webgl', { alpha: false, antialias: false });
      if (!gl) return false;
      program = gl.createProgram();
      gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
      gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
      gl.linkProgram(program);
      gl.useProgram(program);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      var at = gl.getAttribLocation(program, 'at');
      gl.enableVertexAttribArray(at);
      gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
      ['a', 'b', 'blend', 'va', 'vb', 'aspect'].forEach(function (name) {
        where[name] = gl.getUniformLocation(program, name);
      });
      gl.uniform1i(where.a, 0);
      gl.uniform1i(where.b, 1);
      maxTexture = gl.getParameter(gl.MAX_TEXTURE_SIZE);
      return true;
    }

    /* Half the view's height, as a tangent. A tall phone gets a taller view
       rather than a keyhole, and a wide window is stopped before it stretches. */
    function baseTan() {
      var aspect = width / height;
      return aspect >= 1 ? Math.min(0.7, 1.15 / aspect)
        : Math.min(1.0, 0.7 / Math.pow(aspect, 0.55));
    }

    function tanFor(scene, zoom) {
      var tan = baseTan() * zoom;
      /* A phone sweep has no floor or ceiling. Never zoom out past its edges. */
      var reach = Math.min(scene.pitch[1], -scene.pitch[0]);
      if (reach < 85) tan = Math.min(tan, Math.tan(reach * RAD));
      if (scene.hfov < 350)
        tan = Math.min(tan, Math.tan(Math.min(80, scene.hfov / 2) * RAD) / (width / height));
      return tan;
    }

    function keepInside(scene, v) {
      var tan = tanFor(scene, v.zoom);
      var halfV = Math.atan(tan) * DEG;
      var halfH = Math.atan(tan * width / height) * DEG;
      var full = scene.pitch[1] > 85 && scene.pitch[0] < -85;
      v.pitch = full ? clamp(v.pitch, -85, 85) : clamp(
        v.pitch, Math.min(0, scene.pitch[0] + halfV), Math.max(0, scene.pitch[1] - halfV));
      if (scene.hfov < 350) {
        var side = Math.max(0, scene.hfov / 2 - halfH);
        v.yaw = clamp(wrap(v.yaw), -side, side);
      } else {
        v.yaw = wrap(v.yaw);
      }
      return v;
    }

    function eye(scene, v) {
      return [v.yaw * RAD, v.pitch * RAD, tanFor(scene, v.zoom)];
    }

    function resize() {
      var box = stage.getBoundingClientRect();
      if (!box.width || !box.height) return;
      width = box.width;
      height = box.height;
      var ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      if (gl) gl.viewport(0, 0, canvas.width, canvas.height);
      if (current) keepInside(current, view);
      wake();
    }

    function draw() {
      if (!gl || !shown.a || gl.isContextLost()) return;
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, shown.a);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, shown.b || shown.a);
      gl.uniform1f(where.aspect, width / height);
      if (walk) {
        gl.uniform3fv(where.va, eye(walk.from, walk.fromView));
        gl.uniform3fv(where.vb, eye(current, view));
        gl.uniform1f(where.blend, walk.blend);
      } else {
        gl.uniform3fv(where.va, eye(current, view));
        gl.uniform1f(where.blend, 0);
      }
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    /* Frames are drawn when something moved and not otherwise. A tour left open
       on a phone should not be what flattened it. */
    function wake() {
      dirty = true;
      if (!frame && !dead) frame = requestAnimationFrame(tick);
    }

    function tick(now) {
      frame = 0;
      if (dead) return;
      var again = false;
      if (walk) again = stepWalk(now) || again;
      if (auto) again = stepAuto(now) || again;
      if (glide) again = stepGlide(now) || again;
      if (!drag && (Math.abs(spin.yaw) > 0.01 || Math.abs(spin.pitch) > 0.01)) {
        view.yaw += spin.yaw;
        view.pitch += spin.pitch;
        spin.yaw *= 0.92;
        spin.pitch *= 0.92;
        again = true;
      }
      if (current) keepInside(current, view);
      if (dirty || again) {
        dirty = false;
        draw();
        placeMarks();
        turnCone();
        if (options.onDraw && current) options.onDraw();
      }
      if (again) wake();
    }

    /* --- photographs ------------------------------------------------------- */

    function urlFor(scene, small) {
      var sizes = Object.keys(scene.images).map(Number).sort(function (a, b) { return a - b; });
      if (small) return scene.images[sizes[0]];
      var tanH = tanFor(scene, 0.75) * width / height;
      var pixels = canvas.width / (2 * Math.atan(tanH)) * 2 * Math.PI;
      var usable = sizes.filter(function (s) { return s <= maxTexture; });
      if (!usable.length) usable = sizes.slice(0, 1);
      var enough = usable.filter(function (s) { return s >= pixels * 0.8; });
      return scene.images[enough.length ? enough[0] : usable[usable.length - 1]];
    }

    var loading = {};
    function load(url) {
      if (textures[url]) {
        textures[url].used = ++ticket_used;
        return Promise.resolve(textures[url].texture);
      }
      if (loading[url]) return loading[url];
      loading[url] = new Promise(function (resolve, reject) {
        var image = new Image();
        if (/^https?:/.test(url) && url.indexOf(location.origin + '/') !== 0)
          image.crossOrigin = 'anonymous';
        image.onload = function () { resolve(image); };
        image.onerror = function () { reject(new Error('image')); };
        image.src = url;
      }).then(function (image) {
        delete loading[url];
        if (dead) return null;
        var texture = gl.createTexture();
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, image);
        /* Not mipmapped: every view enlarges the photograph, and the seam at
           the back of the sphere would pick the smallest level and show. */
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        textures[url] = { texture: texture, used: ++ticket_used, big: image.width > 2048 };
        evict();
        return texture;
      }, function (error) {
        delete loading[url];
        throw error;
      });
      return loading[url];
    }

    var ticket_used = 0;
    /* A 4096 photograph is 25 MB once decoded. Old phones kill the page long
       before nine rooms' worth. The small ones are cheap and stay. */
    function evict() {
      var big = Object.keys(textures).filter(function (u) { return textures[u].big; })
        .sort(function (a, b) { return textures[a].used - textures[b].used; });
      while (big.length > KEPT_TEXTURES) {
        var url = big.shift();
        var texture = textures[url].texture;
        if (texture === shown.a || texture === shown.b) continue;
        gl.deleteTexture(texture);
        delete textures[url];
      }
    }

    function sharpen(scene) {
      var mine = ticket;
      return load(urlFor(scene)).then(function (texture) {
        if (mine !== ticket || !texture) return;
        if (walk) shown.b = texture; else shown.a = texture;
        wake();
        lookAhead(scene);
      }, function () {
        /* The small one is already on screen. Blurry beats a dead end. */
        if (mine === ticket) say('عکس باکیفیت بارگذاری نشد؛ اتصال را بررسی کنید.', 5000);
      });
    }

    function lookAhead(scene) {
      var network = navigator.connection;
      if (network && network.saveData) return;
      scene.links.forEach(function (link) {
        load(urlFor(scenes[link.to], true)).catch(function () {});
      });
    }

    /* --- going somewhere --------------------------------------------------- */

    function goTo(id, how) {
      how = how || {};
      var scene = scenes[id];
      if (!scene || (current && scene === current && !how.force)) return Promise.resolve();
      if (options.onGo && current && !how.force) { options.onGo(id); return Promise.resolve(); }

      var mine = ++ticket;
      var slow = setTimeout(function () { if (mine === ticket) say('در حال بارگذاری…'); }, 350);
      return load(urlFor(scene, true)).then(function (texture) {
        clearTimeout(slow);
        if (mine !== ticket || !texture) return;
        say('');
        if (walk) endWalk();

        var next = { yaw: scene.start[0], pitch: scene.start[1], zoom: 1 };
        if (how.yaw !== undefined) { next.yaw = how.yaw; next.pitch = how.pitch || 0; }
        /* Through a doorway you come out facing the way you were walking. */
        if (how.link && current && current.heading !== null && scene.heading !== null) {
          next.yaw = wrap(current.heading + how.link.yaw - scene.heading);
          next.pitch = ARRIVE_PITCH;
        } else if (how.link && how.link.arrive !== null && how.link.arrive !== undefined) {
          next.yaw = how.link.arrive;
          next.pitch = ARRIVE_PITCH;
        }
        spin.yaw = spin.pitch = 0;
        glide = null;

        var previous = current;
        if (previous) tell('leave', Object.assign(describe(previous), {
          seconds: Math.round((Date.now() - entered) / 1000)
        }));

        if (previous && shown.a) {
          var from = { yaw: view.yaw, pitch: view.pitch, zoom: view.zoom };
          walk = {
            from: previous, fromView: from, began: 0, blend: 0,
            start: { yaw: from.yaw, pitch: from.pitch, zoom: from.zoom },
            turn: how.link ? wrap(how.link.yaw - from.yaw) : 0,
            closer: how.link && !calm,
            length: calm ? 200 : how.link ? 850 : 450
          };
          shown.b = texture;
        } else {
          shown.a = texture;
        }
        current = scene;
        view = keepInside(scene, next);
        entered = Date.now();
        arrive(scene);
        tell('enter', describe(scene));
        wake();
        return sharpen(scene);
      }, function () {
        clearTimeout(slow);
        if (mine !== ticket) return;
        say('این عکس بارگذاری نشد. اتصال اینترنت را بررسی کنید و دوباره بزنید.', 7000);
      });
    }

    function stepWalk(now) {
      if (!walk.began) walk.began = now;
      var t = clamp((now - walk.began) / walk.length, 0, 1);
      if (walk.closer) {
        var e = ease(clamp(t / 0.8, 0, 1));
        walk.fromView.yaw = walk.start.yaw + walk.turn * Math.min(1, e * 1.5);
        walk.fromView.pitch = walk.start.pitch * (1 - e);
        walk.fromView.zoom = walk.start.zoom * (1 - 0.5 * e);
        walk.blend = ease(clamp((t - 0.35) / 0.65, 0, 1));
      } else {
        walk.blend = ease(t);
      }
      if (t >= 1) { endWalk(); return false; }
      dirty = true;
      return true;
    }

    function endWalk() {
      shown.a = shown.b || shown.a;
      shown.b = null;
      walk = null;
      dirty = true;
      marks.classList.remove('ft-away');
    }

    function arrive(scene) {
      canvas.setAttribute('aria-label', 'عکس ۳۶۰ درجه‌ی ' + scene.name +
        '. برای چرخیدن کلیدهای جهت را بزنید.');
      roomName.textContent = scene.name;
      if (scene.area) el('span', 'ft-area', roomName, fa(scene.area) + ' متر مربع');
      var own = picturesOf(scene.id);
      shotsButton.hidden = !own.length;
      shotsButton.textContent = fa(own.length) + ' عکس از این اتاق';
      buildMarks(scene);
      if (walk) marks.classList.add('ft-away');
      Object.keys(cards).forEach(function (id) {
        if (id === scene.id) cards[id].setAttribute('aria-current', 'true');
        else cards[id].removeAttribute('aria-current');
      });
      if (cards[scene.id]) {
        /* Not scrollIntoView: inside an iframe it scrolls the host's page too. */
        var card = cards[scene.id].getBoundingClientRect(), strip = rooms.getBoundingClientRect();
        rooms.scrollBy({
          left: card.left + card.width / 2 - strip.left - strip.width / 2,
          behavior: calm ? 'auto' : 'smooth'
        });
      }
      markPlan(scene);
      if (options.hash) {
        try { history.replaceState(null, '', '#' + scene.id); } catch (e) { /* sandboxed */ }
      }
    }

    /* --- arrows and notes -------------------------------------------------- */

    var pins = [];

    function buildMarks(scene) {
      marks.innerHTML = '';
      pins = [];
      scene.links.forEach(function (link) {
        var name = scenes[link.to].name;
        var node = el('button', 'ft-link' + (link.hand ? ' ft-hand' : ''), marks);
        node.type = 'button';
        node.setAttribute('aria-label', 'برو به ' + name);
        node.dataset.to = link.to;
        var ring = el('span', 'ft-ring', node);
        /* A disc on the floor is an ellipse, and flatter the further away. */
        ring.style.setProperty('--flat', clamp(Math.sin(-link.pitch * RAD) * 1.25, 0.34, 0.85));
        el('span', 'ft-name', node, name);
        node.addEventListener('click', function () {
          stopAuto();
          goTo(link.to, { link: link });
        });
        pins.push({ node: node, yaw: link.yaw, pitch: link.pitch });
      });
      scene.info.forEach(function (info) {
        var node = el('div', 'ft-info', marks);
        var dot = button('ft-dot', node, info.title, 'info');
        dot.setAttribute('aria-expanded', 'false');
        var card = el('div', 'ft-card', node);
        el('strong', '', card, info.title);
        if (info.text) el('p', '', card, info.text);
        card.hidden = true;
        dot.addEventListener('click', function () {
          card.hidden = !card.hidden;
          dot.setAttribute('aria-expanded', String(!card.hidden));
        });
        pins.push({ node: node, yaw: info.yaw, pitch: info.pitch });
      });
    }

    /* Where a direction in the photograph lands on the screen, or null when it
       is behind the viewer. The shader's arithmetic, run backwards. */
    function project(yaw, pitch) {
      var tan = tanFor(current, view.zoom);
      var dy = (yaw - view.yaw) * RAD, p = pitch * RAD, v = view.pitch * RAD;
      var x = Math.cos(p) * Math.sin(dy), z = Math.cos(p) * Math.cos(dy), y = Math.sin(p);
      var forward = z * Math.cos(v) + y * Math.sin(v);
      var up = y * Math.cos(v) - z * Math.sin(v);
      if (forward < 0.05) return null;
      return [
        (x / forward / (tan * width / height) + 1) / 2 * width,
        (1 - up / forward / tan) / 2 * height
      ];
    }

    function unproject(px, py) {
      var tan = tanFor(current, view.zoom);
      var x = (px / width * 2 - 1) * tan * width / height;
      var y = (1 - py / height * 2) * tan;
      var v = view.pitch * RAD;
      var up = y * Math.cos(v) + Math.sin(v), z = Math.cos(v) - y * Math.sin(v);
      return {
        yaw: wrap(view.yaw + Math.atan2(x, z) * DEG),
        pitch: Math.atan2(up, Math.sqrt(x * x + z * z)) * DEG
      };
    }

    function placeMarks() {
      if (!current) return;
      pins.forEach(function (pin) {
        var at = project(pin.yaw, pin.pitch);
        var seen = at && at[0] > -60 && at[0] < width + 60 && at[1] > -40 && at[1] < height + 40;
        pin.node.hidden = !seen;
        if (seen) pin.node.style.transform =
          'translate(' + at[0].toFixed(1) + 'px,' + at[1].toFixed(1) + 'px)';
      });
    }

    /* --- the plan ---------------------------------------------------------- */

    var SVG = 'http://www.w3.org/2000/svg';
    var planBox = null, sheet = null, cone = null, dots = {};

    function buildPlan() {
      if (!tour.plan) return;
      planBox = el('div', 'ft-plan', root);
      sheet = el('div', 'ft-sheet', planBox);
      sheet.innerHTML = tour.plan.svg;
      var svg = sheet.querySelector('svg');
      svg.removeAttribute('height');
      svg.setAttribute('aria-hidden', 'true');

      cone = document.createElementNS(SVG, 'path');
      cone.setAttribute('class', 'ft-cone');
      svg.appendChild(cone);
      tour.scenes.forEach(function (scene) {
        if (scene.x === null) return;
        var dot = document.createElementNS(SVG, 'circle');
        dot.setAttribute('class', 'ft-spot');
        dot.setAttribute('cx', scene.x);
        dot.setAttribute('cy', scene.y);
        dot.setAttribute('r', 0.24);
        dot.dataset.scene = scene.id;
        svg.appendChild(dot);
        dots[scene.id] = dot;
      });

      /* A room is a far bigger target than the dot in it, so either works. */
      var byRoom = {};
      tour.scenes.forEach(function (s) { (byRoom[s.room] = byRoom[s.room] || []).push(s.id); });
      svg.querySelectorAll('[data-room]').forEach(function (g) {
        if (byRoom[g.dataset.room]) g.classList.add('ft-has');
      });
      svg.addEventListener('click', function (event) {
        if (moved) { moved = false; return; }
        var dot = event.target.closest('[data-scene]');
        var room = event.target.closest('[data-room]');
        var id = dot ? dot.dataset.scene : room && byRoom[room.dataset.room] &&
          byRoom[room.dataset.room][0];
        if (!id) return;
        stopAuto();
        goTo(id);
      });

      var toggle = button('ft-plan-toggle', planBox, 'بزرگ و کوچک کردن نقشه', 'plan');
      toggle.setAttribute('aria-expanded', 'false');
      toggle.addEventListener('click', function () {
        var open = root.classList.toggle('ft-plan-open');
        toggle.setAttribute('aria-expanded', String(open));
        hideHint();
      });

      if (tour.plan.area) {
        el('p', 'ft-total', planBox, 'حدود ' + fa(tour.plan.area) +
          ' متر مربع فضای داخلی، اندازه‌گیری از روی عکس‌ها');
      }
      markPictures(svg);
      clearNames(svg);
      /* A plan measured from the photographs already knows where each was taken. */
      if (editing && !tour.plan.area) dragDot(svg);
    }

    /* How many ordinary photographs each room has, on the room itself. */
    function markPictures(svg) {
      tour.scenes.forEach(function (scene) {
        var own = picturesOf(scene.id);
        if (!own.length || scene.x === null || editing) return;
        var badge = document.createElementNS(SVG, 'g');
        badge.setAttribute('class', 'ft-badge');
        badge.setAttribute('transform', 'translate(' + (scene.x + 0.5) + ' ' + (scene.y - 0.34) + ')');
        badge.innerHTML = '<rect x="-.36" y="-.24" width=".72" height=".48" rx=".12"/>' +
          '<text y=".02" font-size=".34" text-anchor="middle" dominant-baseline="middle"></text>';
        badge.querySelector('text').textContent = fa(own.length);
        badge.addEventListener('click', function (event) {
          event.stopPropagation();
          openGallery(own[0]);
        });
        svg.appendChild(badge);
      });
    }

    /* --- ordinary photographs ---------------------------------------------- */

    function picturesOf(id) {
      return (tour.pictures || []).filter(function (p) { return p.scene === id; });
    }

    var gallery = null;
    function openGallery(first) {
      if (gallery || !first) return;
      stopAuto();
      var from = document.activeElement;
      gallery = el('div', 'ft-gallery', root);
      gallery.setAttribute('role', 'dialog');
      gallery.setAttribute('aria-modal', 'true');
      gallery.setAttribute('aria-label', 'عکس‌های خانه');
      var bar = el('div', 'ft-gallery-bar', gallery);
      var name = el('p', 'ft-gallery-name', bar);
      var visit = el('button', 'ft-visit', bar, 'دیدن در تور ۳۶۰');
      visit.type = 'button';
      var shut = button('ft-tool', bar, 'بستن', 'close');
      /* A native scroller: swiping, momentum and snapping are the browser's. */
      var reel = el('div', 'ft-reel', gallery);
      reel.tabIndex = 0;
      var slides = tour.pictures.map(function (picture) {
        var slide = el('div', 'ft-slide', reel);
        var image = el('img', '', slide);
        image.loading = 'lazy';
        image.alt = 'عکس ' + scenes[picture.scene].name;
        image.width = picture.w;
        image.height = picture.h;
        image.src = picture.url;
        return slide;
      });
      var at = tour.pictures.indexOf(first);
      function show() {
        var picture = tour.pictures[at];
        name.textContent = scenes[picture.scene].name + ' ';
        el('span', 'ft-area', name, fa(at + 1) + ' از ' + fa(slides.length));
      }
      function step(by, smoothly) {
        at = clamp(at + by, 0, slides.length - 1);
        var here = slides[at].getBoundingClientRect(), box = reel.getBoundingClientRect();
        reel.scrollBy({ left: here.left - box.left, behavior: smoothly && !calm ? 'smooth' : 'auto' });
        show();
      }
      reel.addEventListener('scroll', function () {
        var middle = reel.getBoundingClientRect().left + reel.clientWidth / 2;
        slides.forEach(function (slide, i) {
          var r = slide.getBoundingClientRect();
          if (r.left <= middle && r.right > middle && i !== at) { at = i; show(); }
        });
      });
      if (slides.length > 1) {
        /* The page reads right to left, so the next photograph is on the left. */
        button('ft-step ft-step-next', gallery, 'عکس بعدی', 'back')
          .addEventListener('click', function () { step(1, true); });
        button('ft-step ft-step-back', gallery, 'عکس قبلی', 'next')
          .addEventListener('click', function () { step(-1, true); });
      }
      function close() {
        document.removeEventListener('keydown', keys, true);
        gallery.remove();
        gallery = null;
        if (from && from.focus) from.focus();
      }
      function keys(event) {
        if (event.key === 'Escape') close();
        else if (event.key === 'ArrowLeft') step(1, true);
        else if (event.key === 'ArrowRight') step(-1, true);
        else if (event.key === 'Tab') {
          var stops = gallery.querySelectorAll('button');
          var edge = event.shiftKey ? stops[0] : stops[stops.length - 1];
          if (document.activeElement !== edge) return;
          stops[event.shiftKey ? stops.length - 1 : 0].focus();
        } else return;
        event.preventDefault();
        event.stopPropagation();
      }
      document.addEventListener('keydown', keys, true);
      shut.addEventListener('click', close);
      visit.addEventListener('click', function () {
        var id = tour.pictures[at].scene;
        close();
        goTo(id);
      });
      step(0);
      shut.focus();
    }

    /* A plan writes a room's name in its middle, which is exactly where most
       photographs are taken from. The dot stays; the name moves to the nearest
       clear spot, and gives up its smaller lines before it gives up on that. */
    function clearNames(svg) {
      svg.querySelectorAll('[data-room]').forEach(function (g) {
        var texts = Array.prototype.slice.call(g.querySelectorAll('text'));
        var box = g.querySelector('rect,polygon');
        var taken = [];
        tour.scenes.forEach(function (s) {
          if (s.room !== g.dataset.room || s.x === null) return;
          taken.push([s.x - 0.32, s.y - 0.32, s.x + 0.32, s.y + 0.32]);
          if (picturesOf(s.id).length) taken.push([s.x + 0.1, s.y - 0.64, s.x + 0.92, s.y - 0.04]);
        });
        if (!texts.length || !taken.length) return;

        function read(node, name) { return Number(node.getAttribute(name)); }
        var walls;
        if (box.tagName === 'polygon') {
          walls = box.getAttribute('points').split(' ').map(function (p) { return p.split(',').map(Number); });
        } else {
          var bx = read(box, 'x'), by = read(box, 'y');
          var right = bx + read(box, 'width'), bottom = by + read(box, 'height');
          walls = [[bx, by], [right, by], [right, bottom], [bx, bottom]];
        }
        function inside(x, y) {
          return walls.reduce(function (yes, a, i) {
            var b = walls[(i + 1) % walls.length];
            return (a[1] > y) !== (b[1] > y) && x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
              ? !yes : yes;
          }, false);
        }
        var xs = walls.map(function (p) { return p[0]; }), ys = walls.map(function (p) { return p[1]; });
        var spanX = Math.max.apply(null, xs) - Math.min.apply(null, xs);
        var spanY = Math.max.apply(null, ys) - Math.min.apply(null, ys);

        while (texts.length) {
          var x = read(texts[0], 'x'), size = read(texts[0], 'font-size') || 0.45;
          var half = Math.max.apply(null, texts.map(function (t) {
            return t.textContent.length * (read(t, 'font-size') || 0.45) * 0.24;
          }));
          var top = read(texts[0], 'y') - size * 0.6;
          var low = read(texts[texts.length - 1], 'y') + (read(texts[texts.length - 1], 'font-size') || 0.45) * 0.55;
          var best = null;
          for (var dx = -spanX / 2; dx <= spanX / 2; dx += 0.12) {
            for (var dy = -spanY / 2; dy <= spanY / 2; dy += 0.08) {
              var far = Math.hypot(dx, dy);
              if (best && far >= best[2]) continue;
              var l = x - half + dx, r = x + half + dx, t = top + dy, b = low + dy;
              if (!inside(l, t) || !inside(r, t) || !inside(l, b) || !inside(r, b)) continue;
              if (taken.some(function (o) { return l < o[2] && r > o[0] && t < o[3] && b > o[1]; })) continue;
              best = [dx, dy, far];
            }
          }
          if (best) {
            texts.forEach(function (node) {
              node.setAttribute('transform', 'translate(' + best[0].toFixed(3) + ' ' + best[1].toFixed(3) + ')');
            });
            return;
          }
          if (texts.length === 1) {
            if (size < 0.24) return;   // a cupboard: under the dot, then
            texts[0].setAttribute('font-size', size * 0.85);
            continue;
          }
          texts.pop().style.display = 'none';
          if (texts.length === 1) texts[0].setAttribute('y', (Math.min.apply(null, ys) + spanY / 2).toFixed(3));
        }
      });
    }

    var moved = false;
    function dragDot(svg) {
      var held = null;
      function at(event) {
        var point = svg.createSVGPoint();
        point.x = event.clientX;
        point.y = event.clientY;
        return point.matrixTransform(svg.getScreenCTM().inverse());
      }
      svg.addEventListener('pointerdown', function (event) {
        var dot = event.target.closest('[data-scene]');
        if (!dot || dot.dataset.scene !== current.id) return;
        held = { dot: dot, x: event.clientX, y: event.clientY };
        svg.setPointerCapture(event.pointerId);
        event.preventDefault();
      });
      svg.addEventListener('pointermove', function (event) {
        if (!held) return;
        if (!moved && Math.hypot(event.clientX - held.x, event.clientY - held.y) < DRAG_THRESHOLD)
          return;
        moved = true;
        var p = at(event);
        held.dot.setAttribute('cx', p.x);
        held.dot.setAttribute('cy', p.y);
        current.x = p.x;
        current.y = p.y;
        turnCone();
      });
      function drop(event) {
        if (!held) return;
        held = null;
        if (moved && event.type === 'pointerup') tell('move', { x: current.x, y: current.y });
      }
      svg.addEventListener('pointerup', drop);
      svg.addEventListener('pointercancel', drop);
    }

    function markPlan(scene) {
      if (!sheet) return;
      sheet.querySelectorAll('.ft-here').forEach(function (n) { n.classList.remove('ft-here'); });
      if (dots[scene.id]) dots[scene.id].classList.add('ft-here');
      var room = scene.room && sheet.querySelector('[data-room="' + scene.room + '"]');
      if (room) room.classList.add('ft-here');
    }

    function turnCone() {
      if (!cone || !current) return;
      if (current.heading === null || current.x === null) {
        cone.setAttribute('d', '');
        return;
      }
      var half = clamp(Math.atan(tanFor(current, view.zoom) * width / height), 0.2, 0.9);
      var b = (current.heading + view.yaw) * RAD, r = 2.1;
      function edge(angle) {
        return (current.x + r * Math.sin(angle)).toFixed(3) + ' ' +
          (current.y - r * Math.cos(angle)).toFixed(3);
      }
      cone.setAttribute('d', 'M' + current.x + ' ' + current.y + 'L' + edge(b - half) +
        'A' + r + ' ' + r + ' 0 0 1 ' + edge(b + half) + 'Z');
    }

    /* --- the strip of rooms ------------------------------------------------ */

    var rooms = el('nav', 'ft-rooms', root);
    rooms.setAttribute('aria-label', 'اتاق‌ها');
    var cards = {};

    function buildRooms() {
      /* The editor lists the photographs itself, next to where they are added. */
      if (tour.scenes.length < 2 || editing) { rooms.hidden = true; return; }
      tour.scenes.forEach(function (scene) {
        var card = el('button', 'ft-thumb', rooms);
        card.type = 'button';
        var picture = el('img', '', card);
        picture.alt = '';
        picture.loading = 'lazy';
        picture.src = scene.thumb;
        el('span', '', card, scene.name);
        card.addEventListener('click', function () { stopAuto(); goTo(scene.id); });
        cards[scene.id] = card;
      });
    }

    /* --- hands ------------------------------------------------------------- */

    var drag = null, pinch = null, fingers = {};

    stage.addEventListener('pointerdown', function (event) {
      if (event.button || event.target.closest('.ft-card')) return;
      fingers[event.pointerId] = [event.clientX, event.clientY];
      stopAuto();
      glide = null;
      spin.yaw = spin.pitch = 0;
      var ids = Object.keys(fingers);
      if (ids.length === 2) {
        pinch = { apart: spread(), zoom: view.zoom };
        drag = null;
      } else if (ids.length === 1) {
        drag = { x: event.clientX, y: event.clientY, far: false, id: event.pointerId };
      }
    });

    function spread() {
      var p = Object.keys(fingers).map(function (id) { return fingers[id]; });
      return Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) || 1;
    }

    stage.addEventListener('pointermove', function (event) {
      if (!fingers[event.pointerId]) return;
      fingers[event.pointerId] = [event.clientX, event.clientY];
      if (pinch && Object.keys(fingers).length === 2) {
        zoomTo(pinch.zoom * pinch.apart / spread());
        return;
      }
      if (!drag || drag.id !== event.pointerId) return;
      var dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      if (!drag.far) {
        /* Short of this it is still a tap, and the arrow under it gets it. */
        if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
        drag.far = true;
        stage.setPointerCapture(event.pointerId);
        root.classList.add('ft-dragging');
        hideHint();
      }
      drag.x = event.clientX;
      drag.y = event.clientY;
      drag.when = event.timeStamp;
      var perPixel = 2 * tanFor(current, view.zoom) / height * DEG;
      spin.yaw = -dx * perPixel;
      spin.pitch = dy * perPixel;
      view.yaw += spin.yaw;
      view.pitch += spin.pitch;
      stopSensor();
      wake();
    });

    function lift(event) {
      delete fingers[event.pointerId];
      if (Object.keys(fingers).length < 2) pinch = null;
      if (drag && drag.id === event.pointerId) {
        var was = drag.far, when = drag.when;
        drag = null;
        root.classList.remove('ft-dragging');
        if (was) {
          swallow = true;
          setTimeout(function () { swallow = false; }, 0);
          /* A finger that stopped before lifting meant to stop. */
          if (calm || event.timeStamp - when > 80) spin.yaw = spin.pitch = 0;
        }
        wake();
      }
    }
    /* On the window: until a drag begins nothing is captured, and a button let
       go outside the stage would otherwise stay held for ever. */
    window.addEventListener('pointerup', lift);
    window.addEventListener('pointercancel', lift);

    /* A drag that happens to end on an arrow is not a click on it. */
    var swallow = false;
    stage.addEventListener('click', function (event) {
      if (swallow) { event.stopPropagation(); event.preventDefault(); }
    }, true);

    function zoomTo(value) {
      view.zoom = clamp(value, 0.35, 1.25);
      wake();
    }

    stage.addEventListener('wheel', function (event) {
      /* Embedded in a listing, the wheel belongs to the page being scrolled. */
      if (embedded && !document.fullscreenElement && !event.ctrlKey) return;
      event.preventDefault();
      zoomTo(view.zoom * Math.exp(clamp(event.deltaY, -60, 60) * 0.002));
    }, { passive: false });

    canvas.addEventListener('keydown', function (event) {
      var step = { ArrowLeft: [-6, 0], ArrowRight: [6, 0], ArrowUp: [0, 5], ArrowDown: [0, -5] }[event.key];
      if (step) {
        stopAuto();
        stopSensor();
        view.yaw += step[0];
        view.pitch += step[1];
        hideHint();
      } else if (event.key === '+' || event.key === '=') zoomTo(view.zoom * 0.9);
      else if (event.key === '-') zoomTo(view.zoom / 0.9);
      else return;
      event.preventDefault();
      wake();
    });

    /* --- turning by itself ------------------------------------------------- */

    var glide = null;
    function lookAt(yaw, pitch) {
      if (calm) { view.yaw = yaw; view.pitch = pitch || 0; wake(); return; }
      glide = {
        began: 0, yaw: view.yaw, pitch: view.pitch,
        turn: wrap(yaw - view.yaw), tilt: (pitch || 0) - view.pitch
      };
      wake();
    }
    function stepGlide(now) {
      if (!glide.began) glide.began = now;
      var t = ease(clamp((now - glide.began) / 600, 0, 1));
      view.yaw = glide.yaw + glide.turn * t;
      view.pitch = glide.pitch + glide.tilt * t;
      dirty = true;
      if (t >= 1) { glide = null; return false; }
      return true;
    }

    var auto = null, autoButton = null;
    var AUTO_DEGREES = 110, AUTO_SPEED = 13;

    function stepAuto(now) {
      if (walk || !current) { auto.last = now; return true; }
      if (auto.scene !== current.id) {
        auto.scene = current.id;
        auto.turned = 0;
        auto.last = now;
      }
      var step = Math.min(now - auto.last, 60) / 1000 * AUTO_SPEED;
      auto.last = now;
      view.yaw += step;
      auto.turned += step;
      dirty = true;
      if (auto.turned >= AUTO_DEGREES && !auto.waiting) {
        var index = tour.scenes.indexOf(current) + 1;
        if (index >= tour.scenes.length) { stopAuto(); return false; }
        auto.waiting = true;
        var run = auto, next = tour.scenes[index];
        /* Opens left of the scene's own view, so as to sweep across it. */
        goTo(next.id, { yaw: next.start[0] - AUTO_DEGREES / 2, pitch: next.start[1] })
          .then(function () { run.waiting = false; });
      }
      return true;
    }

    function startAuto() {
      stopSensor();
      hideHint();
      auto = { scene: current.id, turned: 0, last: performance.now() };
      setIcon(autoButton, 'pause');
      autoButton.setAttribute('aria-pressed', 'true');
      wake();
    }
    function stopAuto() {
      if (!auto) return;
      auto = null;
      setIcon(autoButton, 'play');
      autoButton.setAttribute('aria-pressed', 'false');
    }

    /* Holding the phone up and turning round. */
    var sensor = null, sensorButton = null;

    function onTilt(event) {
      if (event.alpha === null || !sensor) return;
      var a = event.alpha * RAD, b = event.beta * RAD, g = event.gamma * RAD;
      /* The direction the back of the phone faces, in the world's axes. */
      var x = -Math.cos(a) * Math.sin(g) - Math.sin(a) * Math.sin(b) * Math.cos(g);
      var y = -Math.sin(a) * Math.sin(g) + Math.cos(a) * Math.sin(b) * Math.cos(g);
      var z = -Math.cos(b) * Math.cos(g);
      var yaw = Math.atan2(x, y) * DEG, pitch = Math.asin(clamp(z, -1, 1)) * DEG;
      if (!sensor.live) {
        sensor.live = true;
        sensor.offset = view.yaw - yaw;
        say('');
      }
      view.yaw = yaw + sensor.offset;
      view.pitch = pitch;
      wake();
    }

    function startSensor() {
      stopAuto();
      var kind = window.DeviceOrientationEvent;
      var allowed = kind.requestPermission ? kind.requestPermission() : Promise.resolve('granted');
      allowed.then(function (answer) {
        if (answer !== 'granted') throw new Error('denied');
        sensor = { live: false, offset: 0 };
        window.addEventListener('deviceorientation', onTilt);
        sensorButton.setAttribute('aria-pressed', 'true');
        setTimeout(function () {
          if (sensor && !sensor.live) {
            stopSensor();
            say('حسگر حرکت این گوشی در دسترس نیست. با انگشت بچرخانید.', 5000);
          }
        }, 1200);
      }).catch(function () {
        say('اجازه‌ی حسگر حرکت داده نشد. با انگشت بچرخانید.', 5000);
      });
    }
    function stopSensor() {
      if (!sensor) return;
      sensor = null;
      window.removeEventListener('deviceorientation', onTilt);
      sensorButton.setAttribute('aria-pressed', 'false');
    }

    /* --- buttons ----------------------------------------------------------- */

    function buildTools() {
      if (editing) return;
      if (tour.scenes.length > 1) {
        autoButton = button('ft-tool', tools, 'گردش خودکار', 'play');
        autoButton.setAttribute('aria-pressed', 'false');
        autoButton.addEventListener('click', function () { auto ? stopAuto() : startAuto(); });
      }
      if (window.DeviceOrientationEvent && window.matchMedia('(pointer: coarse)').matches) {
        sensorButton = button('ft-tool', tools, 'چرخاندن با حرکت گوشی', 'phone');
        sensorButton.setAttribute('aria-pressed', 'false');
        sensorButton.addEventListener('click', function () { sensor ? stopSensor() : startSensor(); });
      }
      if ((tour.pictures || []).length) {
        button('ft-tool', tools, 'عکس‌های خانه', 'photos').addEventListener('click', function () {
          openGallery((current && picturesOf(current.id)[0]) || tour.pictures[0]);
        });
      }
      if (options.share) {
        button('ft-tool', tools, 'کپی لینک تور', 'link').addEventListener('click', function () {
          var url = options.share + (current ? '#' + current.id : '');
          var copied = navigator.clipboard ? navigator.clipboard.writeText(url)
            : Promise.reject(new Error('insecure'));
          copied.then(function () { say('لینک همین اتاق کپی شد.', 2500); },
            /* No clipboard without https, which a LAN address does not have. */
            function () { say(url, 12000); });
        });
      }
      if (root.requestFullscreen) {
        button('ft-tool', tools, 'تمام‌صفحه', 'full').addEventListener('click', function () {
          if (document.fullscreenElement) document.exitFullscreen();
          else root.requestFullscreen().catch(function () {
            say('مرورگر اجازه‌ی تمام‌صفحه نداد.', 3000);
          });
        });
      }
    }

    var hint = null;
    function hideHint() {
      if (!hint) return;
      hint.remove();
      hint = null;
    }

    /* No WebGL: the photograph itself, scrolled sideways. Not a tour, but the
       room is still there to be seen. */
    function flat(id) {
      root.classList.add('ft-flat');
      var strip = el('div', 'ft-strip', stage);
      var picture = el('img', '', strip);
      goTo = function (next) {
        current = scenes[next];
        picture.src = urlFor(current);
        picture.alt = 'عکس ۳۶۰ درجه‌ی ' + current.name;
        arrive(current);
        return Promise.resolve();
      };
      goTo(id);
      say('مرورگر شما نمای ۳۶۰ درجه را پشتیبانی نمی‌کند؛ عکس‌ها به‌صورت تخت نشان داده می‌شوند.', 8000);
    }

    /* --- begin ------------------------------------------------------------- */

    buildTools();
    buildPlan();
    buildRooms();

    var observer = new ResizeObserver(resize);
    observer.observe(stage);

    canvas.addEventListener('webglcontextlost', function (event) { event.preventDefault(); });
    canvas.addEventListener('webglcontextrestored', function () {
      textures = {};
      loading = {};
      shown.a = shown.b = null;
      walk = null;
      if (startGl()) { resize(); goTo(current.id, { force: true, yaw: view.yaw, pitch: view.pitch }); }
    });

    var first = scenes[options.scene] ? options.scene : tour.start;
    var ready = Promise.resolve();
    if (!first) {
      say('هنوز عکسی در این تور نیست.');
    } else if (startGl()) {
      resize();
      ready = goTo(first, options.yaw === undefined ? {} : { yaw: options.yaw, pitch: options.pitch });
      if (!editing) {
        hint = el('p', 'ft-hint', root, 'برای دیدن اطراف، عکس را بکشید');
        setTimeout(hideHint, 6000);
      }
    } else {
      flat(first);
    }

    return {
      ready: ready,
      goTo: function (id, how) { return goTo(id, how); },
      lookAt: lookAt,
      view: function () { return { scene: current && current.id, yaw: wrap(view.yaw), pitch: view.pitch }; },
      at: unproject,
      /* For `shape.js`, which draws the room's outline over the photograph. */
      project: project,
      stage: stage,
      wake: wake,
      on: function (fn) { listeners.push(fn); },
      destroy: function () {
        dead = true;
        stopSensor();
        cancelAnimationFrame(frame);
        observer.disconnect();
        window.removeEventListener('pointerup', lift);
        window.removeEventListener('pointercancel', lift);
        var lose = gl && gl.getExtension('WEBGL_lose_context');
        if (lose) lose.loseContext();
        root.innerHTML = '';
        root.classList.remove('ft');
      }
    };
  }

  window.FpaTour = { mount: mount };
})();
