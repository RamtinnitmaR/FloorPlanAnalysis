/* The room's outline, drawn over its photograph for the agent to push into place.

   The outline is in camera heights around the lens (see `tour/shape.py`), so a
   corner's place on the floor and its place on the ceiling are the same two
   numbers seen at two heights. That is what makes this usable in a furnished
   room: when a sofa hides the corner on the floor, the one on the ceiling is
   dragged instead, and both move.

   Agent's page only. A buyer never downloads it. */
(function () {
  'use strict';
  var RAD = Math.PI / 180, DEG = 180 / Math.PI;
  var SVG = 'http://www.w3.org/2000/svg';
  var FURTHEST = 20;

  function make(tag, cls, parent) {
    var node = document.createElementNS(SVG, tag);
    if (cls) node.setAttribute('class', cls);
    parent.appendChild(node);
    return node;
  }

  window.FpaShape = function (viewer) {
    var layer = make('svg', 'fs-layer', viewer.stage);
    var lines = make('g', '', layer), grips = make('g', '', layer);
    var state = null;       // {outline: [[x, y]], ceiling, tapping}
    var held = null, changed = function () {};

    function direction(point, height) {
      var far = Math.hypot(point[0], point[1]) || 1e-6;
      return [Math.atan2(point[0], -point[1]) * DEG, Math.atan(height / far) * DEG];
    }

    /* The spot on the floor under, or the ceiling over, what is being pointed at. */
    function spot(look) {
      var height = look.pitch < 0 ? 1 : state.ceiling;
      var slope = Math.tan(Math.abs(look.pitch) * RAD);
      if (slope < height / FURTHEST) return null;
      var far = height / slope;
      return [far * Math.sin(look.yaw * RAD), -far * Math.cos(look.yaw * RAD)];
    }

    /* A straight wall is a curve in the picture only at the edges of a wide
       view, but it can pass behind the viewer, so it is drawn in pieces. */
    function trace(from, to, h0, h1) {
      var d = '', pen = false, steps = 28;
      for (var i = 0; i <= steps; i++) {
        var t = i / steps;
        var look = direction([from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t],
          h0 + (h1 - h0) * t);
        var at = viewer.project(look[0], look[1]);
        if (!at || Math.abs(at[0]) > 9000 || Math.abs(at[1]) > 9000) { pen = false; continue; }
        d += (pen ? 'L' : 'M') + at[0].toFixed(1) + ' ' + at[1].toFixed(1);
        pen = true;
      }
      return d;
    }

    function draw() {
      if (!state) { layer.style.display = 'none'; return; }
      layer.style.display = '';
      var points = state.outline, count = points.length;
      var paths = [];
      for (var i = 0; i < count; i++) {
        var next = points[(i + 1) % count];
        if (!(state.tapping && i === count - 1)) {
          paths.push(['fs-edge', trace(points[i], next, -1, -1)]);
          paths.push(['fs-edge', trace(points[i], next, state.ceiling, state.ceiling)]);
        }
        paths.push(['fs-up', trace(points[i], points[i], -1, state.ceiling)]);
      }
      while (lines.childNodes.length < paths.length * 2) make('path', '', lines);
      while (lines.childNodes.length > paths.length * 2) lines.removeChild(lines.lastChild);
      paths.forEach(function (path, i) {
        /* Dark under light: it has to show on a white wall and on a black sofa. */
        [lines.childNodes[i], lines.childNodes[paths.length + i]].forEach(function (node, over) {
          node.setAttribute('class', path[0] + (over ? '' : ' fs-under'));
          node.setAttribute('d', path[1]);
        });
      });

      while (grips.childNodes.length < count * 2) {
        var grip = make('circle', 'fs-grip', grips);
        grip.setAttribute('r', 15);
      }
      while (grips.childNodes.length > count * 2) grips.removeChild(grips.lastChild);
      points.forEach(function (point, i) {
        [-1, state.ceiling].forEach(function (height, up) {
          var node = grips.childNodes[i * 2 + up], look = direction(point, height);
          var at = viewer.project(look[0], look[1]);
          node.style.display = at ? '' : 'none';
          node.dataset.corner = i;
          if (at) { node.setAttribute('cx', at[0]); node.setAttribute('cy', at[1]); }
        });
      });
    }

    /* Pulling a corner of a square room keeps it square: the two walls that meet
       there slide, and the corners at their far ends go with them. */
    function pull(index, to) {
      var points = held.outline.map(function (p) { return p.slice(); });
      var count = points.length;
      [index - 1, index].forEach(function (edge) {
        var a = held.outline[(edge + count) % count], b = held.outline[(edge + 1) % count];
        var far = edge === index ? (index + 1) % count : (index - 1 + count) % count;
        var length = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
        var nx = -(b[1] - a[1]) / length, ny = (b[0] - a[0]) / length;
        var by = (to[0] - held.outline[index][0]) * nx + (to[1] - held.outline[index][1]) * ny;
        points[far] = [points[far][0] + nx * by, points[far][1] + ny * by];
      });
      points[index] = to;
      return points;
    }

    grips.addEventListener('pointerdown', function (event) {
      if (event.button || !event.target.dataset.corner) return;
      event.stopPropagation();
      event.preventDefault();
      held = {
        corner: Number(event.target.dataset.corner), id: event.pointerId,
        outline: state.outline.map(function (p) { return p.slice(); })
      };
      event.target.setPointerCapture(event.pointerId);
      layer.classList.add('fs-held');
    });
    grips.addEventListener('pointermove', function (event) {
      if (!held || held.id !== event.pointerId) return;
      event.stopPropagation();
      var box = viewer.stage.getBoundingClientRect();
      var to = spot(viewer.at(event.clientX - box.left, event.clientY - box.top));
      if (!to) return;
      state.outline = state.tapping
        ? held.outline.map(function (p, i) { return i === held.corner ? to : p; })
        : pull(held.corner, to);
      draw();
      changed();
    });
    function drop(event) {
      if (!held || held.id !== event.pointerId) return;
      held = null;
      layer.classList.remove('fs-held');
    }
    grips.addEventListener('pointerup', drop);
    grips.addEventListener('pointercancel', drop);

    return {
      draw: draw,
      show: function (outline, ceiling) {
        state = { outline: outline.map(function (p) { return p.slice(); }), ceiling: ceiling };
        draw();
      },
      hide: function () { state = null; draw(); },
      get: function () { return state; },
      onChange: function (fn) { changed = fn; },
      setCeiling: function (value) { state.ceiling = value; draw(); changed(); },
      /* Corner by corner, for a room that is not a box. */
      startTapping: function () { state = { outline: [], ceiling: state ? state.ceiling : 0.85, tapping: true }; draw(); },
      tap: function () {
        var view = viewer.view(), to = spot(view);
        if (!to) return false;
        state.outline.push(to);
        draw();
        changed();
        return true;
      },
      untap: function () { state.outline.pop(); draw(); changed(); }
    };
  };
})();
