(() => {
  'use strict';
  const form = document.getElementById('stock-editor');
  if (!form) return;
  const type = document.getElementById('tipo-item');
  const photo = document.getElementById('stock-photo');
  const image = document.getElementById('stock-photo-image');
  const empty = document.getElementById('stock-photo-empty');
  const remove = document.getElementById('remover-foto');
  const original = image.getAttribute('src');
  let reading = 0;
  function updateType() {
    const epi = type.value === 'EPI', uniform = type.value === 'Uniforme';
    document.getElementById('campo-categoria').hidden = epi || uniform;
    document.getElementById('campo-ca').hidden = !epi;
    document.getElementById('campo-tamanho').hidden = !epi && !uniform;
    document.getElementById('campo-epi-grupo').hidden = !epi;
    document.getElementById('campo-foto').hidden = epi || uniform;
    document.getElementById('ca').required = epi;
    document.getElementById('tamanho').required = uniform;
    document.getElementById('tamanho-obrigatorio').hidden = !uniform;
    photo.disabled = epi || uniform;
    if (remove) remove.disabled = epi || uniform;
    form.classList.toggle('stock-without-photo', epi || uniform);
  }
  function updatePhoto() {
    const current = ++reading;
    const file = photo.files[0];
    photo.setCustomValidity('');
    if (file && file.size > 10 * 1024 * 1024) photo.setCustomValidity('Escolha uma foto de até 10 MB.');
    if (file && !['image/jpeg','image/png','image/webp'].includes(file.type)) photo.setCustomValidity('Escolha uma foto JPG, PNG ou WebP.');
    if (file && photo.validity.valid) {
      if (remove) remove.checked = false;
      const reader = new FileReader();
      reader.addEventListener('load', () => {
        if (current !== reading) return;
        image.src = reader.result;
        image.hidden = false;
        empty.hidden = true;
      });
      reader.readAsDataURL(file);
    }
    const src = !(remove && remove.checked) ? original : null;
    if (src) image.src = src;
    else image.removeAttribute('src');
    image.hidden = !src;
    empty.hidden = !!src;
    if (!photo.validity.valid) photo.reportValidity();
  }
  photo.addEventListener('change', updatePhoto);
  if (remove) remove.addEventListener('change', () => { if (remove.checked) photo.value = ''; updatePhoto(); });
  type.addEventListener('change', updateType);
  updateType();
})();
