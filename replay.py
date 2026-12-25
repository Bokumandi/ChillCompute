"""Rejeu local du 24 décembre 2026. Aucune commande ni lecture matérielle."""
import csv
import datetime as dt
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'skills/chillcompute/scripts'))
import watch

START = dt.datetime(2026, 12, 24)
STOP = (23 * 3600 + 45 * 60 + 47) * 1000  # borne exclue, millisecondes


def samples():
    for rotation in (6, 7):
        path = ROOT.parent / 'audit/freeze' / f'HWiNFO-live-{rotation}.csv'
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = csv.reader(stream, strict=True)
            header = next(rows)
            if rotation == 6:
                # Trois colonnes ajoutées le 23. Vérifier le schéma de clôture.
                final, = (r for r in rows if r[:2] == header[:2])
                if final[:len(header)-1] != header[:-1]:
                    raise ValueError('Colonnes historiques déplacées')
                header = final
                stream.seek(0)
                rows = csv.reader(stream, strict=True)
                next(rows)
            groups = watch.schema(header)
            gpu, = groups['gpu']
            names = list(map(watch.key, header))
            end = next(i for i in range(gpu+1, len(names))
                       if names[i].startswith('gpu core temperature '))
            activity = []
            for label in ("gpu consommation d'energie [w]", "horloge gpu [mhz]",
                          "charge du coeur du gpu [%]"):
                index, = (i for i in range(gpu+1, end) if names[i] == label)
                activity.append(index)
            for row in rows:
                if row == header or row[:2] == ['', ''] or row[0] == '23.12.2026':
                    continue
                if len(row) != len(header):
                    raise ValueError(f'Largeur incorrecte à la ligne {rows.line_num}')
                point = watch.sample(row, groups)
                ms = round((point[0] - START.timestamp()) * 1000)
                if ms >= STOP:
                    return
                if ms >= 0:
                    sleeping = point[2] == 0 and all(float(row[i]) == 0 for i in activity)
                    yield rotation, (ms, (*point[:2], None if sleeping else point[2], *point[3:]))


def simulate(points):
    legacy, current = watch.Gate(), watch.Gate(coordinated=True)
    busy_gate = watch.Gate(coordinated=True)
    spent = 0
    last_work = None
    latched = False
    for (a, sample), (b, _) in zip(points, points[1:]):
        if b <= a:
            raise ValueError(f'Horodatage non croissant à {a} ms')
        latched |= sample[5] or sample[6]
        old = legacy.update(sample) == 'GO' and not latched
        new = current.update(sample) == 'GO' and not latched
        busy = busy_gate.update(sample) == 'GO' and not latched
        if b - a > 9000:
            legacy.hold('no fresh data')
            current.hold('no fresh data')
            busy_gate.hold('no fresh data')
            continue
        # Le budget se consomme seulement dans le scénario de demande continue.
        # La pause commence à la milliseconde exacte, puis trois mesures sont exigées.
        if last_work is not None and a - last_work >= 180000:
            spent = 0
        stop = min(b, a + 900000 - spent) if busy else a
        if stop > a:
            spent += stop - a
            last_work = stop
            if spent == 900000:
                busy_gate.hold('scheduled', (last_work + 180000)/1000 + START.timestamp())
        yield a, b, old, new, stop


def report(points, intervals, begin):
    rows = [s for t, s in points if t >= begin]
    if not rows:
        raise ValueError('Aucun relevé dans la période')
    gaps = [b-a for (a, _), (b, _) in zip(points, points[1:]) if b > begin and b-a > 9000]
    print(f'\n{dt.datetime.fromtimestamp(rows[0][0])} au {dt.datetime.fromtimestamp(rows[-1][0])}')
    print(f'{len(rows)} mesures, interruptions >9 s : {len(gaps)}, maximum {max(gaps, default=0)/1000:.3f} s')
    for i, label in enumerate(('CPU', 'GPU', 'Disque le plus chaud'), 1):
        values = sorted(s[i] for s in rows if s[i])
        print(f'{label} mesuré à {100*len(values)/len(rows):.2f} % ({len(values)})', end='')
        if values:
            print(f', moyenne {mean(values):.2f}, P95 {values[(95*len(values)-1)//100]}, '
                  f'max {max(values)} °C', end='')
        print()
    print(f'GPU en D3 présumé sur {sum(s[2] is None for s in rows)} relevés, '
          f'inconnu sur {sum(s[2] == 0 for s in rows)}')
    print(f'CPU >= 94 °C sur {sum(s[1] >= 94 for s in rows)} relevés, '
          f'bridage sur {sum(s[4] for s in rows)} ({100*mean(s[4] for s in rows):.2f} %), '
          f'critiques {sum(s[5] for s in rows)}, alarmes SMART {sum(s[6] for s in rows)}')
    valid = previous = idle = busy = 0
    for a, b, old, new, stop in intervals:
        duration = max(0, b - max(a, begin))
        valid += duration
        previous += duration * old
        idle += duration * new
        busy += max(0, stop - max(a, begin))
    if not valid:
        raise ValueError('Aucun intervalle valide')
    print(f'Couverture {valid/1000:.3f} s sur {(STOP-begin)/1000:.3f} s')
    for label, go in [('Ancien, avec ou sans demande', previous),
                      ('Nouveau, sans demande', idle), ('Nouveau, demande continue', busy)]:
        print(f'{label} | GO {go/1000:.3f} s ({100*go/valid:.2f} %), HOLD {(valid-go)/1000:.3f} s')


def intermittent(spans):
    # Even a start at the deadline leaves four minutes idle before the next
    # request. Thus the new idle gate is exact for this fixed-trace scenario.
    print('\nLots CPU de 60 s toutes les 10 min dès 00 h 10, attente plafonnée à 5 min')
    for column, label in [(2, 'Ancien'), (3, 'Nouveau')]:
        windows = iter(row for row in spans if row[column])
        a, b, *_ = next(windows)
        waits = []
        for request in range(600000, STOP-360000, 600000):
            while b <= request:
                a, b, *_ = next(windows, (STOP, STOP))
            waits.append(min(300000, max(0, a-request)))
        print(f'{label} | départ immédiat {waits.count(0)}/{len(waits)}, '
              f'expirations {waits.count(300000)}, attente cumulée {sum(waits)/1000:.1f} s')


if __name__ == '__main__':
    print('Simulation CPU à températures inchangées, budget initial vierge à minuit. '
          'D3 présumé si température, puissance, horloge et charge GPU nulles, sans preuve Windows. '
          'Décision appliquée jusqu’au relevé suivant si écart <= 9 s. Aucun calcul lancé.')
    logs = list(samples())
    data = [point for _, point in logs]
    spans = list(simulate(data))
    report(data, spans, 0)
    report(data, spans, STOP-3600000)
    intermittent(spans)
    print('\nJournal 7 seul, simulation réinitialisée au premier relevé')
    rotation7 = [point for rotation, point in logs if rotation == 7]
    report(rotation7, simulate(rotation7), rotation7[0][0])
