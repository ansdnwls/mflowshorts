const form = document.querySelector('#ranking-form');
const fields = document.querySelector('#ranking-fields');
const picker = document.querySelector('#ranking-files');
const list = document.querySelector('#ranking-clips');
const submit = document.querySelector('#ranking-submit');
const status = document.querySelector('#ranking-status');
const preview = document.querySelector('#ranking-preview');
const download = document.querySelector('#ranking-download');
const files = new Map();

function updateRanks() {
    const rows = [...list.children];
    rows.forEach((row, index) => {
        row.querySelector('strong').textContent = `${rows.length - index}위 · ${files.get(row).name}`;
        row.querySelector('[data-action="up"]').disabled = index === 0;
        row.querySelector('[data-action="down"]').disabled = index === rows.length - 1;
    });
    submit.disabled = rows.length === 0;
}

picker.addEventListener('change', () => {
    const selected = [...picker.files];
    picker.value = '';
    if (files.size + selected.length > 5 || selected.some(file => !file.size || file.size > 200 * 1024 * 1024)) {
        status.textContent = '영상은 최대 5개, 파일당 200MB까지 올릴 수 있습니다.';
        return;
    }
    for (const file of selected) {
        const row = document.createElement('li');
        row.innerHTML = `<div class="ranking-row"><strong></strong>
            <button type="button" data-action="up">↑ 위로</button>
            <button type="button" data-action="down">↓ 아래로</button>
            <button type="button" data-action="remove">삭제</button></div>
            <video controls playsinline preload="metadata"></video>
            <label>순위별 제목<input name="title" maxlength="20" required></label>
            <div class="ranking-row ranking-times">
            <label>시작 (초)<input name="start" type="number" min="0" step="0.001" value="0" required></label>
            <label>끝 (초)<input name="end" type="number" min="0.001" step="0.001" placeholder="원본 끝"></label></div>`;
        const video = row.querySelector('video');
        video.addEventListener('loadedmetadata', () => {
            if (!Number.isFinite(video.duration)) return;
            const duration = Math.round(video.duration * 1000) / 1000;
            row.querySelector('[name="start"]').max = duration;
            const end = row.querySelector('[name="end"]');
            end.max = duration;
            end.placeholder = duration;
        });
        video.src = URL.createObjectURL(file);
        files.set(row, file);
        list.append(row);
    }
    status.textContent = '';
    updateRanks();
});

list.addEventListener('click', event => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const row = button.closest('li');
    if (button.dataset.action === 'up') list.insertBefore(row, row.previousElementSibling);
    if (button.dataset.action === 'down') list.insertBefore(row.nextElementSibling, row);
    if (button.dataset.action === 'remove') {
        URL.revokeObjectURL(row.querySelector('video').src);
        files.delete(row);
        row.remove();
    }
    updateRanks();
    if (button.isConnected && !button.disabled) button.focus();
    else if (row.isConnected) row.querySelector('[name="title"]').focus();
    else picker.focus();
});

form.addEventListener('submit', async event => {
    event.preventDefault();
    const rows = [...list.children];
    const clips = rows.map(row => ({
        title: row.querySelector('[name="title"]').value,
        start: Number(row.querySelector('[name="start"]').value),
        end: row.querySelector('[name="end"]').valueAsNumber ||
            Math.round(row.querySelector('video').duration * 1000) / 1000,
        size: files.get(row).size,
    }));
    if (clips.some(clip => !Number.isFinite(clip.end) || clip.end <= clip.start)) {
        status.textContent = '각 영상의 끝 시점을 시작보다 뒤로 지정해 주세요.';
        return;
    }
    if (clips.reduce((total, clip) => total + clip.end - clip.start, 0) > 60.001) {
        status.textContent = '편집 구간 합계가 60초 이하가 되도록 시작과 끝을 조정해 주세요.';
        return;
    }
    fields.disabled = true;
    status.textContent = '영상을 업로드하고 MP4를 만드는 중입니다.';
    try {
        const settings = JSON.stringify({title: document.querySelector('#ranking-title').value, clips});
        const response = await fetch('/api/ranking/render', {
            method: 'POST',
            body: new Blob([settings + '\n', ...rows.map(row => files.get(row))]),
        });
        if (!response.ok) throw new Error((await response.json()).error);
        const url = URL.createObjectURL(await response.blob());
        if (download.href) URL.revokeObjectURL(download.href);
        download.href = preview.src = url;
        download.hidden = preview.hidden = false;
        status.textContent = '완성 영상이 준비됐습니다.';
    } catch (error) {
        status.textContent = error.message || '랭킹 영상 만들기에 실패했습니다.';
    } finally {
        fields.disabled = false;
    }
});
