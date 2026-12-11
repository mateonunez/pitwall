function showLoadError() {
  document.getElementById('connection').dataset.state = 'offline';
  document.getElementById('status').textContent = 'Could not load Pitwall';
}

const deadline = setTimeout(showLoadError, 8000);
import('./app.js').then(() => {
  document.getElementById('reload').hidden = true;
  document.getElementById('refresh').hidden = false;
}).catch((error) => {
  showLoadError();
  console.error(error);
}).finally(() => clearTimeout(deadline));
