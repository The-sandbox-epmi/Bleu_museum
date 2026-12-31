// Day or night, chosen with the moon button: before the first paint, or the page flashes white. The rest is in app.js
try {
  const chosen = JSON.parse(localStorage.getItem('night'));
  if (chosen) document.documentElement.classList.add(chosen);
} catch {}  // storage blocked: the computer's setting
