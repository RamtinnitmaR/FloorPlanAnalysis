/* The agent's page. Everything here is a plain form that works by itself; this
   adds the two things a form cannot know, which way the photograph is facing
   and how much of a thirty-megabyte upload has gone. */
(function () {
  'use strict';
  var data = JSON.parse(document.getElementById('data').textContent);
  var box = document.getElementById('tour');
  var problem = document.getElementById('problem');
  var viewer = null, shape = null;

  function go(scene) { location.href = data.base + (scene ? '?scene=' + encodeURIComponent(scene) : ''); }
  function complain(text) {
    problem.textContent = text;
    problem.hidden = false;
    problem.scrollIntoView({ block: 'center' });
  }

  if (box) {
    var options = { edit: true, scene: data.scene, onGo: go };
    options.onDraw = function () { if (shape) shape.draw(); };
    if (data.yaw !== null) { options.yaw = data.yaw; options.pitch = data.pitch || 0; }
    viewer = FpaTour.mount(box, data.tour, options);
    window.fpaTour = viewer;
    viewer.on(function (event) {
      if (event.event !== 'move') return;
      var form = document.createElement('form');
      form.method = 'post';
      form.action = data.base + '/move';
      var view = viewer.view();
      var fields = { scene: data.scene, x: event.x, y: event.y, yaw: view.yaw, pitch: view.pitch };
      Object.keys(fields).forEach(function (name) {
        var input = document.createElement('input');
        input.type = 'hidden';
        input.name = name;
        input.value = fields[name];
        form.appendChild(input);
      });
      document.body.appendChild(form);
      form.submit();
    });
  }

  /* The room's shape: guessed by the server, agreed with the agent, and only
     then sent back. The guess is slow (a second or so), so it is asked for
     after the page is up. */
  if (data.shape && viewer) (function () {
    var form = document.getElementById('shape'), size = document.getElementById('size');
    var slider = document.getElementById('ceiling'), settled = size.textContent;
    shape = FpaShape(viewer);
    form.hidden = false;

    function mode(name) {
      form.querySelectorAll('[data-mode]').forEach(function (part) { part.hidden = part.dataset.mode !== name; });
      box.classList.toggle('shaping', name === 'pull' || name === 'tap');
    }
    function number(value) {
      return value.toLocaleString('fa', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
    }
    function measure() {
      var state = shape.get(), k = data.shape.height, points = state.outline;
      if (points.length < 3) { size.textContent = ''; return; }
      var twice = 0;
      points.forEach(function (p, i) {
        var q = points[(i + 1) % points.length];
        twice += p[0] * q[1] - q[0] * p[1];
      });
      function side(i) {
        return Math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1]) * k;
      }
      size.textContent = (points.length === 4
        ? number(Math.max(side(0), side(1))) + ' × ' + number(Math.min(side(0), side(1))) + ' متر، ' : '') +
        number(Math.abs(twice) / 2 * k * k) + ' متر مربع';
    }
    function pull(outline, ceiling) {
      shape.show(outline, ceiling);
      slider.value = ceiling;
      mode('pull');
      measure();
    }
    function ask() {
      mode('wait');
      shape.hide();
      fetch(data.base + '/guess?scene=' + encodeURIComponent(data.scene)).then(function (answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
      }).then(function (found) { pull(found.outline, found.ceiling); }, function () {
        /* Four metres by four: as good a start as any for pulling corners. */
        pull([[1.3, -1.3], [1.3, 1.3], [-1.3, 1.3], [-1.3, -1.3]], 0.85);
      });
    }

    shape.onChange(measure);
    slider.addEventListener('input', function () { shape.setCeiling(Number(slider.value)); });
    var does = {
      edit: function () { pull(data.shape.outline, data.shape.ceiling || 0.85); },
      tap: function () { shape.startTapping(); mode('tap'); measure(); },
      corner: function () {
        if (!shape.tap()) complain('این نقطه خیلی دور است. + را پایین‌تر، روی گوشه‌ی کف، یا بالاتر، روی گوشه‌ی سقف ببرید.');
      },
      undo: function () { shape.untap(); },
      again: ask,
      finish: function () {
        if (shape.get().outline.length < 4) complain('دست‌کم چهار گوشه لازم است.');
        else form.requestSubmit(form.querySelector('[data-do=save]'));
      }
    };
    form.querySelectorAll('[data-do]').forEach(function (button) {
      var act = does[button.dataset.do];
      if (act) button.addEventListener('click', act);
    });
    form.addEventListener('submit', function () {
      var state = shape.get();
      form.elements.outline.value = JSON.stringify(state.outline);
      form.elements.ceiling.value = state.ceiling;
    });
    if (data.shape.outline) { mode('done'); size.textContent = settled; } else ask();
  })();

  document.querySelectorAll('[data-look]').forEach(function (button) {
    button.addEventListener('click', function () { viewer.lookAt(Number(button.dataset.look), -6); });
  });

  document.querySelectorAll('form[data-view]').forEach(function (form) {
    form.addEventListener('submit', function () {
      var view = viewer.view();
      form.elements.yaw.value = view.yaw;
      form.elements.pitch.value = view.pitch;
    });
  });

  /* Deleting asks in place: the first press arms the button. `confirm()` is
     blocked in the iframe a host application is likely to show this in. */
  document.querySelectorAll('form[data-ask]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (form.dataset.sure) return;
      event.preventDefault();
      form.dataset.sure = '1';
      form.querySelector('button').textContent = form.dataset.ask;
    });
  });

  /* One file at a time, so that a dropped connection loses one photograph and
     the rest are already safe. */
  document.querySelectorAll('form.upload').forEach(function (form) {
    var input = form.querySelector('input[type=file]');
    var label = input.parentNode.firstChild;
    input.addEventListener('change', function () {
      var files = Array.prototype.slice.call(input.files), count = files.length;
      var failures = [], last = null;
      if (!count) return;
      form.classList.add('busy');

      (function next() {
        var file = files.shift();
        if (!file) {
          form.classList.remove('busy');
          label.textContent = 'افزودن عکس';
          input.value = '';
          if (failures.length) complain(failures.join(' '));
          else go(last);
          return;
        }
        var which = count > 1 ? (count - files.length).toLocaleString('fa') + ' از ' + count.toLocaleString('fa') + ' · ' : '';
        var body = new FormData();
        body.append('files', file);
        form.querySelectorAll('input[type=hidden]').forEach(function (field) {
          body.append(field.name, field.value);
        });
        var request = new XMLHttpRequest();
        request.open('POST', form.action);
        request.setRequestHeader('X-Requested-With', 'fpa');
        request.upload.onprogress = function (event) {
          if (!event.lengthComputable) return;
          var share = event.loaded / event.total;
          label.textContent = which + (share < 1
            ? share.toLocaleString('fa', { style: 'percent' }) : 'در حال آماده‌سازی…');
        };
        request.onload = function () {
          var answer = {};
          try { answer = JSON.parse(request.responseText); } catch (e) { /* a proxy's own page */ }
          if (answer.scene) last = answer.scene;
          else failures.push(file.name + ': ' + ((answer.problems || [])[0] ||
            'سرور عکس را نپذیرفت (خطای ' + request.status.toLocaleString('fa') + ').'));
          next();
        };
        request.onerror = function () {
          failures.push(file.name + ': اتصال قطع شد؛ دوباره بفرستید.');
          next();
        };
        request.send(body);
      })();
    });
  });

  document.querySelectorAll('[data-copy]').forEach(function (button) {
    button.addEventListener('click', function () {
      var field = document.getElementById(button.dataset.copy);
      field.select();
      var done = function () { button.textContent = 'کپی شد'; };
      if (navigator.clipboard) navigator.clipboard.writeText(field.value).then(done, function () {});
      else if (document.execCommand('copy')) done();   // http on the office network
    });
  });
})();
