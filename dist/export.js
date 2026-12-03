function exportTelegram(idx) {
  const v = DB.visits[idx];
  if (!v || !v.store) {
    alert('Отчёт не найден');
    return;
  }

  let text = `🟦 ITL Engineer\n`;
  text += `📍 ${v.store.address}\n`;
  text += `🏷 ${v.store.zone} • ${v.store.network}\n\n`;

  const problems = v.checklist.filter(i => !i.ok || i.qty > 0);
  if (problems.length === 0) {
    text += '✔ Нарушений не выявлено';
  } else {
    problems.forEach((p, i) => {
      text += `${i + 1}. ${p.id}\n`;
      if (p.qty > 0) text += `   Привезти: ${p.qty}\n`;
      if (p.date) text += `   Дата: ${p.date}\n`;
      if (p.comment) text += `   Комментарий: ${p.comment}\n`;
      text += `\n`;
    });
  }

  if (navigator.share) {
    navigator.share({ text }).catch(error => {
      if (error.name !== 'AbortError') console.warn('Share failed:', error);
    });
  } else if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => alert('Отчёт скопирован. Его можно вставить в Telegram.'))
      .catch(() => alert(text));
  } else {
    alert(text);
  }
}
