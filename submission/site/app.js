(function () {
  var slides = Array.prototype.slice.call(document.querySelectorAll('.slide'));
  var dots = document.getElementById('dots');
  var counter = document.getElementById('counter');
  var barTitle = document.getElementById('bartitle');
  var prev = document.getElementById('prev');
  var next = document.getElementById('next');
  var shell = document.getElementById('deckshell');
  var index = 0;

  slides.forEach(function (slide, i) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = String(i + 1);
    b.setAttribute('aria-label', 'Slide ' + (i + 1) + ': ' + slide.dataset.title);
    b.addEventListener('click', function () { show(i); });
    dots.appendChild(b);
  });

  function show(i, silent) {
    index = Math.max(0, Math.min(slides.length - 1, i));
    slides.forEach(function (s, n) { s.classList.toggle('is-on', n === index); });
    Array.prototype.forEach.call(dots.children, function (d, n) {
      d.classList.toggle('on', n === index);
    });
    counter.textContent = String(index + 1).padStart(2, '0') + ' / ' + slides.length;
    barTitle.textContent = slides[index].dataset.title || '';
    prev.disabled = index === 0;
    next.disabled = index === slides.length - 1;
    if (!silent && history.replaceState) history.replaceState(null, '', '#slide-' + (index + 1));
  }

  prev.addEventListener('click', function () { show(index - 1); });
  next.addEventListener('click', function () { show(index + 1); });

  document.addEventListener('keydown', function (e) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'ArrowLeft') { show(index - 1); }
    else if (e.key === 'ArrowRight') { show(index + 1); }
  });

  var m = /#slide-(\d+)/.exec(location.hash);
  var q = new URLSearchParams(location.search).get('slide');
  var start = m ? parseInt(m[1], 10) : (q ? parseInt(q, 10) : 1);
  show(isNaN(start) ? 0 : start - 1, true);
  shell.focus({ preventScroll: true });
})();