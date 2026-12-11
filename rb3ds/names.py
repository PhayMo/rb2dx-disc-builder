from .chartconv import KEYS_MODES

GENRES = ['Alternative', 'Classic Rock', 'Metal', 'Pop Rock', 'Rock', 'Progressive', 'Emo', 'Glam', 'Indie Rock',
          'Other', 'Punk', 'Country', 'New Wave']
TIERS = ['Auto', '0 - Warmup', '1 - Apprentice', '2 - Solid', '3 - Moderate', '4 - Challenging']
ICON_MODES = ['Original icon', 'Original icon + badge', 'Custom image', 'Custom image + badge']
DEFAULT_LABEL_TITLE = 'Rock Band 3 Custom\nCustom Songs Edition\nMTV/Harmonix'
KEYS_LABELS = dict(KEYS_MODES)
KEYS_FROM_LABEL = {v: k for k, v in KEYS_LABELS.items()}
IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp')
BADGE_COLORS = {'Red': (200, 30, 30), 'Orange': (230, 120, 0), 'Green': (20, 140, 40),
                'Blue': (30, 80, 200), 'Purple': (130, 40, 170), 'Black': (20, 20, 20)}


def fmt_len(ms):
    return f'{ms // 60000}:{ms // 1000 % 60:02d}'


def keys_summary(m):
    if not m.get('has_keys'):
        return '-'
    k = m.get('keys') or {}
    if k.get('action') == 'merge':
        if not k.get('measures'):
            return f"not used ({k['target']} plays throughout)"
        return f"in {k['target']} ({k['measures']} meas.)"
    if k.get('action') == 'replace':
        return f"replaces {k['target']}"
    return 'ignored'


def parts_summary(m):
    gen = set(m.get('generated_parts') or [])
    return ', '.join(k for k in ('drums', 'bass', 'guitar', 'vocals') if k not in gen) or '-'
