/* The agent's page. Everything here is a plain form that works by itself; this
   adds the two things a form cannot know, which way the photograph is facing
   and how much of a thirty-megabyte upload has gone. */
(function () {
  'use strict';
  var data = JSON.parse(document.getElementById('data').textContent);
  var box = document.getElementById('tour');
  var problem = document.getElementById('problem');
  var viewer = null;

  function go(scene) { location.href = data.base + (scene ? '?scene=' + encodeURIComponent(scene) : ''); }
  function complain(text) {
    problem.textContent = text;
    problem.hidden = false;
    problem.scrollIntoView({ block: 'center' });
  }

  if (box) {
    var options = { edit: true, scene: data.scene, onGo: go };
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
        body.append('room_id', form.elements.room_id.value);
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
