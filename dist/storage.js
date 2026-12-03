function readStoredJson(key, fallback) {
  try {
    const value = localStorage.getItem(key);
    return value ? JSON.parse(value) : fallback;
  } catch (error) {
    console.error('Storage read failed:', key, error);
    return fallback;
  }
}

const DB = {
  visits: readStoredJson('visits', []),
  currentVisit: readStoredJson('currentVisit', {
    store: null,
    checklist: [],
    status: 'draft',
    startedAt: new Date().toISOString()
  })
};

if (!Array.isArray(DB.visits)) DB.visits = [];
if (!DB.currentVisit || typeof DB.currentVisit !== 'object') {
  DB.currentVisit = {
    store: null, checklist: [], status: 'draft',
    startedAt: new Date().toISOString()
  };
}
if (!Array.isArray(DB.currentVisit.checklist)) DB.currentVisit.checklist = [];

function save() {
  try {
    localStorage.setItem('visits', JSON.stringify(DB.visits));
    localStorage.setItem('currentVisit', JSON.stringify(DB.currentVisit));
  } catch (error) {
    console.error('Storage write failed:', error);
    alert('Не удалось сохранить данные на устройстве. Проверьте свободное место.');
  }
}
