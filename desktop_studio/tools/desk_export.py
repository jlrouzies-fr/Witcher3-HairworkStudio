r"""desk_export - package a Desktop Groom Studio edit into a ready mod folder, starting from the character's OWN build.

  py desktop_studio\tools\desk_export.py --cfg <cfg> --edits <x_edits.json> --look <x_look.json> --geo <x_geo.json>
                                         --mod <modName> --tag <tag> [--limit 1.2] [--stiffness <map.png>]

What it does (nothing is installed; output = build\desktop_studio\<cfg>\export\):
  1. Loads the build's own redfur (desk_prep.find_fur: build\hairlab\<round>\furs\<cfg>__<comp>.redfur). Everything the
     Studio did not touch stays byte-for-byte: bone table, collision, physicalMaterials / graphicalMaterials /
     levelOfDetail / materialSets, density texture import, splineMultiplier.
  2. Geometry: only when the edit list is not empty, the guides / growth faces / UVs / bone weights / bounding box are
     replaced by what the Studio shows (<x>_geo.json, fur frame).
  3. Look: only the values in <x>_look.json "set" (= values that differ from the build) are written, to the top level
     and to materialSets (as redfur.write does). The CR2W type of each value is taken from the fur itself (or from the
     material source fur of the preset), never guessed when it exists.
  4. Stiffness map (opt-in, only when painted): an inline DXT1 xbm (R = stiffness, G = root stiffness) next to the
     redfur in the bundle, referenced by physicalMaterials.stiffness.stiffnessTex / rootStiffnessTex with
     stiffnessTexChannel RED / rootStiffnessTexChannel GREEN (fields of the 5.0 CFurMeshResource; vanilla
     woman_succubus growthmesh uses them). Because the build's UVs come from the card atlas (many faces share texels),
     a painted map switches the fur to UNIQUE per-face UVs: the Studio re-bakes the density map (and the colour map when
     the fur uses one) into that atlas (--density-png / --colour-png) and they ship as two more inline xbm.
  5. Budget: the Studio's hair estimate vs the reference build is logged as information only (2026-10-15: never refuses).
     Performance check (2026-10-13, tools/hairworks/perf_budget.py): when the geometry is replaced, WARNS (2026-10-15:
     never refuses) on invalid solver input (zero-length segments, guides under 5 mm, shared roots, zero-area growth faces: Crach ~0.1 FPS and
     Dettlaff ~2 FPS in game, L255) or hair metres over the cap; `py tools\hairworks\perf_budget.py ops <geo>` writes
     the fix ops. --allow-perf is kept as a no-op.
  6. Packages <mod>\content\blob0.bundle + metadata.store with w3lib (the pipeline's writer) + the character's w2ent
     from its release mod (mods\<mod>), INSTALL_INSTRUCTIONS.txt, and a zip. Also writes <char>_<tag>_config.json: the
     build's config + "edits" + the look changes as look.extra_set keys (a pipeline config proposal; rename it to a new
     <char>_l<round>_<tag> before using it in a HairLab plan). A build of a non-default hairstyle ("style" config key)
     uses <char>_<style> in those names: <char>_<style>_<tag>_config.json, variant <char>_<style>_l<round>_<tag>.
  7. --release (opt-in, "Export for release (requires Core)" in the Studio): the same self-contained mod (same redfur
     and textures as the dev export) plus a requirement script content\scripts\local\hwfa_req_<mod>_<crc>.ws that calls
     the "Hairwork for All - Core" functions (core/hwcore.py: HairworkForAllCore_Required_GetItFromNexus13996 and
     HairworkForAllCore_v<major>_<minor>): without the Core the game's script compiler fails naming the missing
     function, so the game will refuse to start without the Core. REQUIREMENTS.txt and hairworkforall_mod.json
     ("requires_core": <version>) are written next to content\, and INSTALL_INSTRUCTIONS.txt gets the requirement line.
     Second requirement (2026-10-11): Graphics Control (Nexus) with PT hair > 'Hair root transparency mode' = 0
     (hwcore.gc_requirement_line; path-traced hair shows see-through gaps in mode 1), in all three files.
     Without --release the export is unchanged (dev export).
  8. Beard fur (2026-10-14, Studio Beard mode): a config with a second, beard fur (desk.json "beard_fur",
     tools/hairworks/beard.py) ships that fur too, from the config's current build (build\desktop_studio\furs\
     <cfg>__hb_*.redfur), at the release mod's in-game path of the same component. --beard-edits / --beard-look /
     --beard-geo (the Studio's <char>_<tag>_beard_*.json) rewrite its geometry (only when there are ops) and look values
     exactly as 2. / 3. do for the hair fur; perf guard vs the beard as built (short stubble guides only warn); no stiffness map. Each fur goes to the
     redfur entry of its own component (an entry named <comp>.redfur, else the first entry as before).
  9. Tied hair (2026-12-07, Studio issue 2; opt-in, only when the project marks guides as tied): geo "tied"
     {"mask": [0 / 1 per guide], "look": {path: [hint, value]}, "skin": [{"bone", "w", "mask"}]}. Growth faces whose three
     guides are all tied leave the simulated fur and go to a second fur <comp>_tied.redfur with
     physicalMaterials.simulation.simulate = 0 (same look, maps and bones; "look" values on that fur only), as the
     pipeline's studio_geo.frozen_fur does. Faces that join tied and loose guides stay in the simulated fur (logged).
     "skin" blends tied guides onto a bone by name (the bun bob; entries on the same guide share one weight budget,
     2026-12-08): a bone the fur does not have is appended to the tied fur's bone table from the vanilla hair card mesh's
     own skeleton (its dangle bones, checked against the dangle rig the hair entity imports), like hairpipe.pin_setup. Every
     w2ent of the mod gets a second fur component <comp>_tied (template.add_fur_component) with an empty card fallback
     mesh (buffers0.bundle). No "tied" key = nothing of this runs and the export is as before.
"""
import argparse
import copy
import glob
import json
import os
import shutil
import struct
import sys
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
HW = os.path.join(ROOT, 'tools', 'hairworks')
sys.path.insert(0, HERE)
sys.path.insert(0, HW)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import desk_prep  # noqa: E402
import perf_budget  # noqa: E402
from cr2w_edit import CR2WDoc, Chunk, v_import  # noqa: E402
import redfur as RF  # noqa: E402

ENUM_TYPES = {'densityTexChannel': 'EHairTextureChannel', 'stiffnessTexChannel': 'EHairTextureChannel',
              'rootStiffnessTexChannel': 'EHairTextureChannel'}

# 2026-10-15 (export audit, tools/hairworks/export_audit.py): CR2W types of the fur properties that are not Float / Color /
# Vector, read from the 117 vanilla furs of the game (each has one type in every fur that carries it). A Studio look value for
# one of these keys is an int / string in the project ("auto" hint), so when the fur being edited does not carry the property
# (the W3 stiffnessBone block, useCollision and strandBlendMode are missing from every beard fur and from Yennefer / Anna /
# Graden / Ciri-wavy: the fur's material source has no such property) resolve_type had no type and SKIPPED the value: the Studio
# showed it, the game never got it. With w3_keys on, the value is written with the type below. Opt-in: off for edit_fur()
# unless the caller says so (beard.py studio_geo_beard.w3_keys, hairpipe studio_geo.w3_keys), so every existing build is
# byte-identical; on by default in main() (the Studio's own export, a new file), --no-w3-keys restores the old output.
W3_KEY_TYPES = {'stiffnessBoneEnable': 'Bool', 'stiffnessBoneIndex': 'Uint32', 'stiffnessBoneAxis': 'Uint32',
                'useCollision': 'Bool', 'simulate': 'Bool', 'usePixelDensity': 'Bool', 'castShadows': 'Bool',
                'useBackfaceCulling': 'Bool', 'useViewfrustrumCulling': 'Bool', 'enableDetailLOD': 'Bool',
                'enableDistanceLOD': 'Bool', 'enableLOD': 'Bool', 'priority': 'Uint32', 'clumpNumSubclumps': 'Uint32',
                'diffuseBoneIndex': 'Uint32', 'strandBlendMode': 'EHairStrandBlendModeType'}


def find_type(doc, struct_bytes, path):
    """CR2W type name of path (list) inside a struct value, or None."""
    try:
        items = RF.parse_struct(struct_bytes)
    except AssertionError:
        return None
    for ni, ti, val in items:
        if doc.names[ni] == path[0]:
            if len(path) == 1:
                return doc.names[ti]
            return find_type(doc, val, path[1:])
    return None


def resolve_type(doc, ch, path, hint, value, log, w3_keys=False):
    p = ch.get(path[0])
    t = find_type(doc, p.value, path[1:]) if p is not None else None
    if t is None:
        ms = ch.get('materialSets')
        if ms is not None and path[0] in ('physicalMaterials', 'graphicalMaterials'):
            t = find_type(doc, ms.value, list(path))
    if t is None and w3_keys and path[-1] in W3_KEY_TYPES and not isinstance(value, (list, dict)):
        t = W3_KEY_TYPES[path[-1]]
    if t is None:
        if hint in ('Color', 'Vector', 'Float'):
            t = hint
        elif path[-1] in ENUM_TYPES:
            t = ENUM_TYPES[path[-1]]
        elif isinstance(value, float):
            t = 'Float'
        else:
            log('  skipped %s: unknown CR2W type for %r' % ('.'.join(path), value))
            return None
    return t


def encode(doc, typ, value):
    if typ == 'Color':
        v = list(value) + [255] * (4 - len(value))
        return RF.enc_color(doc, v[:4])
    if typ == 'Vector':
        return RF.enc_vec(doc, (list(value) + [0, 0, 0, 0])[:4])
    if typ == 'Float':
        return struct.pack('<f', float(value))
    if typ == 'Bool':
        return struct.pack('<B', int(value))
    if typ in ('Uint32', 'Int32'):
        return struct.pack('<I' if typ == 'Uint32' else '<i', int(value))
    if typ.startswith('E'):
        return struct.pack('<H', doc.name(str(value)))
    raise ValueError(typ)


def apply_value(doc, ch, path, typ, val):
    roots = [tuple(path)]
    if path[0] in ('physicalMaterials', 'graphicalMaterials'):
        roots.append(('materialSets',) + tuple(path))
    for pth in roots:
        pr = ch.get(pth[0])
        if pr is None:
            continue
        pr.value = RF.set_or_add(doc, pr.value, list(pth[1:]), typ, val)


def set_geometry(doc, ch, geo):
    G = [np.asarray(g, float) for g in geo['guides']]
    pts = np.concatenate(G)
    ends, n = [], 0
    for g in G:
        n += len(g)
        ends.append(n - 1)
    F = np.asarray(geo['F'], int).reshape(-1, 3)
    U = np.asarray(geo['uv'], float).reshape(-1, 2)
    ev = RF.enc_vec
    ch.set('positions', 'array:2,0,Vector', RF.arr([ev(doc, list(p) + [1.0]) for p in pts]))
    ch.set('endIndices', 'array:2,0,Uint32', RF.arr([struct.pack('<I', e) for e in ends]))
    ch.set('faceIndices', 'array:2,0,Uint32', RF.arr([struct.pack('<I', int(i)) for i in F.reshape(-1)]))
    ch.set('uvs', 'array:2,0,Vector2', RF.arr([ev(doc, uv, 'XY') for uv in U]))
    ch.set('boneIndices', 'array:2,0,Vector', RF.arr([ev(doc, [float(x) for x in b]) for b in geo['bone_idx']]))
    ch.set('boneWeights', 'array:2,0,Vector', RF.arr([ev(doc, [float(x) for x in b]) for b in geo['bone_w']]))
    mn, mx = pts.min(0) - 0.02, pts.max(0) + 0.02
    bb = lambda v, nm: struct.pack('<HHI', doc.name(nm), doc.name('Vector'), 4 + 51) + ev(doc, list(v) + [1.0])
    ch.set('boundingBox', 'Box', b'\0' + bb(mn, 'Min') + bb(mx, 'Max') + b'\0\0')
    set_colliders(doc, ch, geo.get('colliders'))
    set_collision_r(ch, geo.get('collision_r'))


def set_colliders(doc, ch, cj):
    """2026-10-14 opt-in: the Studio project's WHOLE collider set (Studio Colliders section / studio_fit_colliders), geo
    "colliders" {spheres [{bone, bone_name, local, r}], capsules [[i, j]]}. Replaces boneSphereIndexArray / RadiusArray /
    LocalPosArray / boneCapsuleIndices (the arrays collision.fit writes). Every bone must be one of the fur's bones (name
    checked against boneNames); sphere / capsule limits are the vanilla maxima (85 / 75). No key = the fur's collision is
    untouched, so every existing build is byte-identical."""
    if not cj:
        return
    sp, cp = cj['spheres'], cj['capsules']
    if len(sp) > 85 or len(cp) > 75:
        raise SystemExit('colliders: %d spheres / %d capsules exceed the vanilla maximum 85 / 75' % (len(sp), len(cp)))
    bn = ch.get('boneNames')
    if bn is None:
        raise SystemExit('colliders: the fur has no boneNames')
    nb, = struct.unpack_from('<I', bn.value, 0)
    names = struct.unpack_from('<%dH' % nb, bn.value, 4)
    for i, s_ in enumerate(sp):
        b = int(s_['bone'])
        if b >= nb or names[b] != doc.name(s_['bone_name']):
            raise SystemExit('colliders: sphere %d is bound to bone %r (slot %d) which is not that slot of this fur: base the build '
                             'on the config the Studio project was made on' % (i, s_['bone_name'], b))
    for a, b in cp:
        if not (0 <= a < len(sp) and 0 <= b < len(sp)):
            raise SystemExit('colliders: capsule (%d, %d) out of range' % (a, b))
    ch.set('boneSphereLocalPosArray', 'array:2,0,Vector', RF.arr([RF.enc_vec(doc, [float(x) for x in s_['local']] + [0.0]) for s_ in sp]))
    ch.set('boneSphereIndexArray', 'array:2,0,Uint32', RF.arr([struct.pack('<I', int(s_['bone'])) for s_ in sp]))
    ch.set('boneSphereRadiusArray', 'array:2,0,Float', RF.arr([struct.pack('<f', float(s_['r'])) for s_ in sp]))
    ch.set('boneCapsuleIndices', 'array:2,0,Uint32', RF.arr([struct.pack('<I', int(i)) for c in cp for i in c]))


def set_collision_r(ch, cr):
    """2026-10-14 opt-in: the Studio project's collision sphere radius overrides (studio_collision_band), geo
    "collision_r" [{i, bone, r_old, r}]. Each sphere must still be the one the Studio saw (same bone, radius within
    0.5 mm), else the build stops. No key = the fur's collision is untouched."""
    if not cr:
        return
    pr, pi = ch.get('boneSphereRadiusArray'), ch.get('boneSphereIndexArray')
    if pr is None or pi is None:
        raise SystemExit('collision_r: the fur has no collision spheres')
    n, = struct.unpack_from('<I', pr.value, 0)
    rad = list(struct.unpack_from('<%df' % n, pr.value, 4))
    m, = struct.unpack_from('<I', pi.value, 0)
    idx = list(struct.unpack_from('<%dI' % m, pi.value, 4))
    for e in cr:
        i = int(e['i'])
        if i >= n or i >= m or idx[i] != int(e['bone']) or abs(rad[i] - float(e['r_old'])) > 5e-4:
            raise SystemExit('collision_r: sphere %d is not the one the Studio project was made on (bone / radius differ): '
                             'base the build on the config the project was opened on' % i)
        rad[i] = float(e['r'])
    ch.set('boneSphereRadiusArray', 'array:2,0,Float', RF.arr([struct.pack('<f', r) for r in rad]))


def split_tied(geo, log):
    """Studio "tied" guides (geo "tied".mask) -> (simulated geo, tied geo or None). A growth face goes to the tied fur
    when its three guides are all tied; every other face stays simulated, with all of its guides (a tied guide of a
    mixed face is simulated there). Tied guides without a tied face are dropped from the tied fur."""
    T = geo.get('tied') or {}
    n = len(geo['guides'])
    mask = np.asarray(T.get('mask') or [], bool)
    if not mask.any():
        return geo, None
    if len(mask) != n:
        raise SystemExit('tied: the mask has %d entries, the groom has %d guides' % (len(mask), n))
    F = np.asarray(geo['F'], int).reshape(-1, 3)
    fz = mask[F]
    all_f = fz.all(1)
    mixed = int((fz.any(1) & ~all_f).sum())
    if not all_f.any():
        log('tied: %d guides are marked, but no growth face has three tied guides: nothing to split' % int(mask.sum()))
        return geo, None
    if all_f.all():
        raise SystemExit('tied: every growth face is tied, no simulated hair would be left. Untie the loose strands '
                         '(or set the whole fur to not simulated with the look value simulate = 0).')

    def sub(sel, keep):
        idx = np.flatnonzero(keep)
        remap = -np.ones(n, int)
        remap[idx] = np.arange(len(idx))
        g = {k: v for k, v in geo.items() if k != 'tied'}
        for k in ('guides', 'bone_idx', 'bone_w'):
            g[k] = [geo[k][i] for i in idx]
        g['F'] = remap[F[sel]].tolist()
        g['uv'] = [geo['uv'][i] for i in np.flatnonzero(sel)]
        return g, idx

    used_sim = np.zeros(n, bool)
    used_sim[F[~all_f].reshape(-1)] = True
    used_tied = np.zeros(n, bool)
    used_tied[F[all_f].reshape(-1)] = True
    sim, _ = sub(~all_f, used_sim | ~mask)
    tied, tidx = sub(all_f, used_tied)
    tied.pop('colliders', None)
    tied.pop('collision_r', None)
    tied['_src'] = tidx.tolist()            # index in the Studio's guide list (for the skin masks)
    log('tied: %d of %d growth faces (%d guides) -> second fur, not simulated; simulated fur keeps %d faces / %d guides%s'
        % (int(all_f.sum()), len(F), len(tidx), int((~all_f).sum()), len(sim['guides']),
           '; %d faces join tied and loose guides and stay simulated' % mixed if mixed else ''))
    return sim, tied


def add_bones(doc, ch, names, mesh_rel, log, dyng_rels=None):
    """append bones (by name) to a fur's bone table from the skeleton of the vanilla hair card mesh (its dangle bones),
    parent = bone 0 (head), as hairpipe.pin_setup does -> {name: bone index}. Bones the fur already has are reused.
    dyng_rels: the dangle rig(s) the hair entity imports (main() reads them from the mod's w2ent)."""
    bn = ch.get('boneNames')
    nb, = struct.unpack_from('<I', bn.value, 0)
    ids = list(struct.unpack_from('<%dH' % nb, bn.value, 4))
    out, new = {}, []
    for nm in names:
        if doc.name_idx.get(nm) in ids:
            out[nm] = ids.index(doc.name_idx[nm])
        elif nm not in new:
            new.append(nm)
    if not new:
        return out
    if not mesh_rel:
        raise SystemExit('tied skin: bone(s) %s are not in the fur and the build has no hair card mesh to take them from' % ', '.join(new))
    import gamefiles as G
    mb = G.mesh_bones(mesh_rel)
    rig = {n: np.asarray(m, float) for n, m in zip(mb['names'], mb['rig'])}
    miss = [n for n in new if n not in rig]
    if miss:
        raise SystemExit('tied skin: bone(s) %s are neither in the fur nor in the hair mesh %s (its bones: %s)'
                         % (', '.join(miss), mesh_rel, ', '.join(mb['names'])))
    # 2026-12-08 (as the in-game tested Ciri / Triss bun builds check it, Studio issue 2): the bone must be a node of the
    # hair's dangle rig, the skeleton the fur component follows in game. The rig is the CDyngResource the hair entity
    # imports (dyng_rels). Its file name is not the card mesh's: Ciri c_05_wa__ciri.w3dyng matches, Cerys is
    # c_16_wa__cerys_dyng.w3dyng, Keira c_01_wa__keira_dyng.w3dyng; <card mesh>.w3dyng is only the fallback when the
    # entity names no rig.
    from cr2w_reader import CR2WFile
    rels = [r for r in (dyng_rels or [mesh_rel[:-len('.w2mesh')] + '.w3dyng']) if G.exists(r)]
    if not rels:
        log('tied skin: note: no dangle rig found to check %s against (looked for %s)'
            % (', '.join(new), ', '.join(dyng_rels or [mesh_rel[:-len('.w2mesh')] + '.w3dyng'])))
    else:
        nodes = {}
        for r in rels:
            dy = CR2WFile(G.get(r)).tree()[0]
            nodes.update(zip(dy['nodeNames'], dy['nodeParents']))
        off = [n for n in new if n not in nodes]
        if off:
            raise SystemExit('tied skin: bone(s) %s are in the hair mesh but not in its dangle rig %s: nothing would move '
                             'them in game' % (', '.join(off), ', '.join(rels)))
        odd = {n: nodes[n] for n in new if nodes[n] != 'head'}
        if odd:
            log('tied skin: note: dangle parent(s) %s are not head; the fur parents the bone(s) to bone 0' % odd)

    def app(key, items, count_key=None):
        pr = ch.get(key)
        k, = struct.unpack_from('<I', pr.value, 0)
        assert k == nb, (key, k, nb)
        pr.value = struct.pack('<I', k + len(items)) + pr.value[4:] + b''.join(items)

    app('boneNames', [struct.pack('<H', doc.name(n)) for n in new])
    app('boneRigMatrices', [RF.enc_mat(doc, rig[n].tolist()) for n in new])
    app('boneParents', [struct.pack('<i', 0) for n in new])
    if ch.get('boneVertexEpsilons') is not None:
        app('boneVertexEpsilons', [struct.pack('<f', 0.151) for n in new])
    app('bindPoses', [RF.enc_mat(doc, np.linalg.inv(rig[n]).tolist()) for n in new])
    ch.set('boneCount', 'Uint32', struct.pack('<I', nb + len(new)))
    for k, n in enumerate(new):
        out[n] = nb + k
    log('tied skin: bone(s) %s appended to the tied fur from %s' % (', '.join(new), mesh_rel))
    return out


def skin_tied(tied, skin, bone_ix, log):
    """blend the masked tied guides onto bones. All entries that cover a guide share ONE budget: existing weights x
    (1 - sum of their w), each bone gets its own w (2026-12-08: a bun on two dangle bones, as on Triss, is
    head 1 - w / bone A w/2 / bone B w/2; applied one after the other the second entry would shrink the first).
    One entry = existing x (1 - w), the bone gets w, as before. A sum above 1 is refused. 4 influences per guide: a new
    bone takes a free slot, else the smallest of the guide's own weights (logged) and the rest is renormalised. Refused:
    more than 4 bones on a guide, and 4 new bones on a guide whose own weights still count (sum under 1): they would
    take every slot and the guide would leave its own bones (head) altogether."""
    src = tied['_src']
    ents = [(e['bone'], bone_ix[e['bone']], float(e['w']), e.get('mask') or []) for e in (skin or [])]
    cnt = [0] * len(ents)
    srcset = set(src)
    n_drop, w_drop = 0, 0.0
    for j, i in enumerate(src):
        es = [(q, b, w) for q, (_, b, w, m) in enumerate(ents) if i < len(m) and m[i]]
        if not es:
            continue
        tot = sum(w for _, _, w in es)
        if tot > 1.0 + 1e-6:
            raise SystemExit('tied skin: guide %d is weighted %.3f in all to %s (more than 1)'
                             % (i, tot, ', '.join(ents[q][0] for q, _, _ in es)))
        bi, bw = [int(x) for x in tied['bone_idx'][j]], [float(x) * (1.0 - tot) for x in tied['bone_w'][j]]
        here = {b for _, b, _ in es}
        own = {bi[s] for s in range(4) if bw[s] > 0.0}
        names_here = ', '.join(dict.fromkeys(ents[q][0] for q, _, _ in es))
        if len(here) > 4:
            raise SystemExit('tied skin: guide %d is weighted to %d bones (%s): a guide holds 4 bone weights'
                             % (i, len(here), names_here))
        if len(here) == 4 and own and not (here & own):
            raise SystemExit('tied skin: guide %d is weighted to 4 new bones (%s) with %.3f in all: they would take all 4 '
                             'bone weights of the guide and it would leave its own bones. Use at most 3 bones there, or '
                             'weights that sum to 1' % (i, names_here, tot))
        fixed = set()
        lost = 0.0
        for q, b, w in es:
            k = next((s for s in range(4) if bi[s] == b and (bw[s] > 0.0 or s in fixed)), None)
            if k is None:
                free = [s for s in range(4) if s not in fixed and bw[s] <= 0.0]
                k = free[0] if free else min((s for s in range(4) if s not in fixed), key=lambda s: bw[s])
                lost += bw[k]
                bw[k], bi[k] = 0.0, b
            bw[k] += w
            fixed.add(k)
            cnt[q] += 1
        if lost > 0.0:
            n_drop += 1
            w_drop = max(w_drop, lost)
        t = sum(bw)
        tied['bone_idx'][j] = bi
        tied['bone_w'][j] = [x / t for x in bw] if t > 0 else bw
    for q, (name, _, w, m) in enumerate(ents):
        skipped = sum(1 for i, v in enumerate(m) if v and i not in srcset)
        log('tied skin: %d guides weighted %.3f to %s%s' % (cnt[q], w, name,
            '; %d masked guides are not in the tied fur (ignored)' % skipped if skipped else ''))
    if n_drop:
        log('tied skin: note: %d guide(s) had no free bone weight: the smallest of their own weights (up to %.3f) was '
            'dropped and the rest renormalised, so the bones there get a little more than asked' % (n_drop, w_drop))


def tied_fur_bytes(main_bytes, tied, look_set, skin, mesh_rel, log, w3_keys=True, dyng_rels=None):
    """the tied fur: the finished simulated fur (look, maps, bones, textures) with the tied geometry, simulate = 0, the
    tied-only look values and the skin bones (same recipe as studio_geo.frozen_fur_bytes)."""
    doc = CR2WDoc.parse(main_bytes)
    ch = Chunk(doc, 0)
    changed = []
    if skin:
        ix = add_bones(doc, ch, [e['bone'] for e in skin], mesh_rel, log, dyng_rels)
        skin_tied(tied, skin, ix, log)
    set_geometry(doc, ch, dict(tied, colliders=None, collision_r=None))
    apply_value(doc, ch, ['physicalMaterials', 'simulation', 'simulate'], 'Bool', encode(doc, 'Bool', 0))
    for path, (hint, value) in (look_set or {}).items():
        pth = path.split('.')
        typ = resolve_type(doc, ch, pth, hint, value, log, w3_keys)
        if typ is None:
            continue
        apply_value(doc, ch, pth, typ, encode(doc, typ, value))
        changed.append(path)
    ch.commit()
    out = doc.to_bytes()
    RF.verify(out)
    return out, changed


def stiffness_xbm(png, path, n=512):
    import headtex
    from PIL import Image
    im = Image.open(png).convert('RGB')
    im = im.resize((n, n), Image.LANCZOS)
    rgb = np.asarray(im, np.float64)
    return headtex.make_xbm(headtex.DXT1_PROXY, n, n, headtex.encode_dxt1(rgb), path, n // 4 * 8)


def pick_redfur(names, comp):
    """in-game redfur path of a fur component (entry <...>\\<comp>.redfur), else None"""
    for n in names:
        if comp and os.path.basename(n.replace('\\', '/')).lower() == (comp + '.redfur').lower():
            return n
    return None


def edit_fur(fur_path, edits, look, geo, release, allow_perf, density, log, base_geo=None, w3_keys=False):
    """the beard fur (Studio Beard mode): geometry (when there are ops) + look values, as main() does for the hair fur
    -> (bytes, changed)"""
    src_bytes = open(fur_path, 'rb').read()
    doc = CR2WDoc.parse(src_bytes)
    ch = Chunk(doc, 0)
    if release:
        for k in ('importFile', 'importFileTimeStamp', 'importUnitsScale'):
            ch.remove(k)
    changed = []
    if edits.get('ops'):
        dens = (look.get('set', {}).get('physicalMaterials.volume.density') or [None, None])[1] or density
        pr = perf_budget.check(geo, density=dens)
        log('beard perf budget: %s%s' % (json.dumps(pr['metrics']), ''.join('\n  warning: ' + w for w in pr['warnings'])))
        # beard.py builds stubble with guides under 5 mm (Zoltan as built: 220 of 1429) and those beards run in game:
        # short guides are a warning here; the other errors block only when the edit makes them worse than the build
        m = pr['metrics']
        b0 = perf_budget.check(base_geo, density=density)['metrics'] if base_geo else {}
        worse = [k for k in ('guides_zero_segments', 'dup_roots', 'tiny_faces') if m[k] > b0.get(k, 0)]
        if m['hair_m_close'] > perf_budget.HAIR_M_MAX and m['hair_m_close'] > b0.get('hair_m_close', 0):
            worse.append('hair_m_close')
        if m['guides_short'] > b0.get('guides_short', 0):
            log('  warning: %d beard guides under %.0f mm (%d as built)' % (m['guides_short'], perf_budget.MIN_GUIDE_MM, b0.get('guides_short', 0)))
        if worse:
            msg = 'perf check (beard): worse than the build: ' + ', '.join('%s %s (built %s)' % (k, m[k], b0.get(k, 0)) for k in worse)
            log('warning (budget is information only, 2026-10-15): ' + msg)
        set_geometry(doc, ch, geo)
        changed.append('geometry (%d guides, %d faces)' % (len(geo['guides']), len(geo['F'])))
    for path, (hint, value) in look.get('set', {}).items():
        pth = path.split('.')
        typ = resolve_type(doc, ch, pth, hint, value, log, w3_keys)
        if typ is None:
            continue
        apply_value(doc, ch, pth, typ, encode(doc, typ, value))
        changed.append(path)
    ch.commit()
    if release and core_unretarget(doc):
        changed.append('release: legacy Core v1 texture imports -> game textures')
    out = doc.to_bytes() if changed else src_bytes
    RF.verify(out)
    return out, changed


def hwcore():
    p = os.path.join(ROOT, 'core')
    if p not in sys.path:
        sys.path.insert(0, p)
    import hwcore as K
    return K


def core_unretarget(doc):
    r"""release export: imports that still point at a v1.0.0 Core texture copy (dlc\hairworkforall\core\textures\...)
    go back to the game's own texture (the Core ships no textures). -> number of imports changed (0 for furs built since
    the Core script, so the redfur stays byte-identical to the dev export's)."""
    K = hwcore()
    n = 0
    for im in doc.imports:
        van = K.legacy_vanilla(im[0])
        if van:
            off = len(doc.blob)
            doc.blob += van.encode('utf-8') + b'\0'
            im[0], im[3] = van, off
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    for k in ('cfg', 'edits', 'look', 'geo', 'mod', 'tag'):
        ap.add_argument('--' + k, required=True)
    ap.add_argument('--limit', type=float, default=1.2)
    ap.add_argument('--stiffness')
    ap.add_argument('--density-png', dest='density_png')
    ap.add_argument('--colour-png', dest='colour_png')
    ap.add_argument('--release', action='store_true', help='release export: requires the Hairwork for All Core')
    ap.add_argument('--allow-perf', action='store_true', help='export despite performance-budget errors (dev only)')
    ap.add_argument('--no-w3-keys', dest='w3_keys', action='store_false',
                    help='old behaviour: skip look values whose CR2W type the fur does not show (stiffnessBone*, useCollision, strandBlendMode)')
    ap.add_argument('--beard-edits', dest='beard_edits', help='Studio Beard mode: edits of the beard fur')
    ap.add_argument('--beard-look', dest='beard_look')
    ap.add_argument('--beard-geo', dest='beard_geo')
    a = ap.parse_args()
    log = print
    if not a.mod.startswith('mod') or not a.mod.replace('_', '').isalnum():
        raise SystemExit('mod folder name must start with "mod" and use letters, digits and _ only')
    geo = json.load(open(a.geo))
    b = geo.get('budget', {})
    # budget = information only (user 2026-10-15): never refuses; GPU cost is judged from in-game measurements
    log('budget: %.0f %% of %s (information only)' % (b.get('ratio', 0) * 100, b.get('ref')))
    edits = json.load(open(a.edits))
    look = json.load(open(a.look))
    if edits.get('ops') or geo.get('unique_uv'):
        dens = (look.get('set', {}).get('physicalMaterials.volume.density') or [None, None])[1] or perf_budget.base_density(a.cfg)
        pr = perf_budget.check(geo, density=dens)
        log('perf budget: %s%s' % (json.dumps(pr['metrics']), ''.join('\n  warning: ' + w for w in pr['warnings'])))
        if pr['errors']:
            msg = 'perf check: ' + '; '.join(pr['errors']) + r' (fix: py tools\hairworks\perf_budget.py ops <geo> -o fix.json)'
            log('warning (never blocks, 2026-10-15): ' + msg)
    # 2026-12-07 opt-in (Studio issue 2): tied guides -> a second, not simulated fur (see 9. above)
    tied_spec = geo.get('tied') or {}
    geo, tied_geo = split_tied(geo, log)
    fur = desk_prep.find_fur(a.cfg)
    if not fur:
        raise SystemExit('no built redfur for ' + a.cfg)
    D = json.load(open(os.path.join(ROOT, 'build', 'desktop_studio', a.cfg, 'desk.json')))
    mod = D.get('mod') or {}
    if not mod.get('redfur'):
        raise SystemExit('no release mod for %s (mods\\%s): the in-game redfur path and w2ent are unknown. Build it once '
                         'with the pipeline (hairpipe build) first.' % (D.get('character'), mod.get('mod')))
    src_bytes = open(fur, 'rb').read()
    doc = CR2WDoc.parse(src_bytes)
    ch = Chunk(doc, 0)
    if a.release:        # authoring metadata of a third-party legacy skeleton (dev repo only) must never ship
        for k in ('importFile', 'importFileTimeStamp', 'importUnitsScale'):
            ch.remove(k)
    changed = []
    if edits.get('ops') or geo.get('unique_uv') or tied_geo:
        set_geometry(doc, ch, geo)
        changed.append('geometry (%d guides, %d faces)' % (len(geo['guides']), len(geo['F'])))
    elif geo.get('colliders') or geo.get('collision_r'):
        # 2026-10-14: collider edits alone (Colliders section / studio_fit_colliders, studio_collision_band) leave the guides as they are
        set_colliders(doc, ch, geo.get('colliders'))
        set_collision_r(ch, geo.get('collision_r'))
        changed.append('colliders (%d spheres, %d capsules)' % (len((geo.get('colliders') or {}).get('spheres', [])), len((geo.get('colliders') or {}).get('capsules', []))))
    for path, (hint, value) in look.get('set', {}).items():
        p = path.split('.')
        typ = resolve_type(doc, ch, p, hint, value, log, a.w3_keys)
        if typ is None:
            continue
        apply_value(doc, ch, p, typ, encode(doc, typ, value))
        changed.append(path)
    redfur_rel = pick_redfur(mod['redfur'], D.get('comp')) or mod['redfur'][0]
    extra_files = []
    # the beard fur of a beard config (current build), edited in the Studio's Beard mode or as built
    bf = D.get('beard_fur') or {}
    bf_path = os.path.join(ROOT, bf['fur_path']) if bf.get('fur_path') else None
    if bf_path and os.path.normcase(os.path.abspath(bf_path)) == os.path.normcase(os.path.abspath(fur)):
        bf_path = None                       # a beard-only build: the beard is the fur above
    b_edits = json.load(open(a.beard_edits)) if a.beard_edits else {}
    b_look = json.load(open(a.beard_look)) if a.beard_look else {}
    if (b_edits.get('ops') or b_look.get('set')) and not bf_path:
        raise SystemExit('beard edits given, but %s has no beard fur build' % a.cfg)
    if bf_path:
        b_comp = os.path.basename(bf_path)[:-len('.redfur')].split('__', 1)[-1]
        b_rel = pick_redfur(mod['redfur'], b_comp)
        if not b_rel and (b_edits.get('ops') or b_look.get('set')):
            # 2026-10-16 (Olgierd mcp_3 / L481): desk.json caches the release mod's entry list from prep time. The
            # Studio's retry builds the config with `hairpipe build --release` (which writes the beard entry) and runs
            # this export again, but the stale cached list still had no beard entry, so the retry failed too. Re-read
            # the release mod's bundle now; only this failing path changes (exports that found the entry are untouched).
            _C = json.load(open(os.path.join(HW, 'chars', a.cfg + '.json'))) if os.path.exists(os.path.join(HW, 'chars', a.cfg + '.json')) else {}
            fresh = desk_prep.mod_info(_C, D.get('character') or a.cfg.split('_')[0])
            if fresh.get('bundle') and pick_redfur(fresh['redfur'], b_comp):
                log('release mod %s re-read (%s): %d redfur / %d w2ent entries (the pack listed %d / %d)' % (
                    fresh['mod'], fresh['bundle'], len(fresh['redfur']), len(fresh['w2ent']), len(mod['redfur']), len(mod.get('w2ent', []))))
                mod = fresh
                redfur_rel = pick_redfur(mod['redfur'], D.get('comp')) or mod['redfur'][0]
                b_rel = pick_redfur(mod['redfur'], b_comp)
        if not b_rel and (b_edits.get('ops') or b_look.get('set')):
            raise SystemExit('the release mod %s has no %s.redfur entry: build the beard config once with the pipeline '
                             '(hairpipe build) so its in-game path is known' % (mod.get('mod'), b_comp))
        if b_rel and b_rel != redfur_rel:
            b_geo = json.load(open(a.beard_geo)) if a.beard_geo else {}
            b_dens = float((((bf.get('physical') or {}).get('volume') or {}).get('density')) or 1.0)
            b_bytes, b_changed = edit_fur(bf_path, b_edits, b_look, b_geo, a.release, a.allow_perf, b_dens, log,
                                          base_geo=dict(guides=bf.get('guides') or [], F=bf.get('F') or []), w3_keys=a.w3_keys)
            extra_files.append((b_rel, b_bytes))
            log('beard redfur: %s -> %s, %d bytes; changed: %s' % (os.path.relpath(bf_path, ROOT), b_rel, len(b_bytes),
                                                                   ', '.join(b_changed) or 'nothing'))
    if a.stiffness:
        xbm_rel = redfur_rel[:-len('.redfur')] + '_stiffness.xbm'
        extra_files.append((xbm_rel, stiffness_xbm(a.stiffness, xbm_rel)))
        imp = v_import(doc.add_import(xbm_rel, 'CBitmapTexture'))
        for pth, typ, val in ((['physicalMaterials', 'stiffness', 'stiffnessTex'], 'handle:CBitmapTexture', imp),
                              (['physicalMaterials', 'stiffness', 'rootStiffnessTex'], 'handle:CBitmapTexture', imp),
                              (['physicalMaterials', 'stiffness', 'stiffnessTexChannel'], 'EHairTextureChannel', struct.pack('<H', doc.name('RED'))),
                              (['physicalMaterials', 'stiffness', 'rootStiffnessTexChannel'], 'EHairTextureChannel', struct.pack('<H', doc.name('GREEN')))):
            apply_value(doc, ch, pth, typ, val)
        changed.append('stiffness map ' + xbm_rel)
    # unique UVs (painted stiffness map): the density / colour textures were re-baked into the per-face atlas
    base_rel = redfur_rel[:-len('.redfur')]
    if a.density_png:
        rel = base_rel + '_density.xbm'
        extra_files.append((rel, stiffness_xbm(a.density_png, rel, 2048)))
        imp = v_import(doc.add_import(rel, 'CBitmapTexture'))
        apply_value(doc, ch, ['physicalMaterials', 'volume', 'densityTex'], 'handle:CBitmapTexture', imp)
        apply_value(doc, ch, ['physicalMaterials', 'volume', 'densityTexChannel'], 'EHairTextureChannel', struct.pack('<H', doc.name('RED')))
        changed.append('density map re-baked to unique UVs ' + rel)
    if a.colour_png:
        rel = base_rel + '_colour.xbm'
        extra_files.append((rel, stiffness_xbm(a.colour_png, rel, 2048)))
        imp = v_import(doc.add_import(rel, 'CBitmapTexture'))
        for k in ('rootColorTex', 'tipColorTex'):
            apply_value(doc, ch, ['graphicalMaterials', 'color', k], 'handle:CBitmapTexture', imp)
        changed.append('colour map re-baked to unique UVs ' + rel)
    ch.commit()
    if a.release:
        n_legacy = core_unretarget(doc)
        if n_legacy:
            changed.append('release: %d legacy Core v1 texture import(s) -> game textures' % n_legacy)
    out_bytes = doc.to_bytes() if changed else src_bytes
    RF.verify(out_bytes)
    log('redfur: %s -> %d bytes; changed: %s' % (os.path.relpath(fur, ROOT), len(out_bytes), ', '.join(changed) or 'nothing'))
    # package
    from w3lib import write_legacy_bundle, write_legacy_metadata_store, bundle_entries, bundle_read
    out_dir = os.path.join(ROOT, 'build', 'desktop_studio', a.cfg, 'export')
    mod_dir = os.path.join(out_dir, a.mod)
    if os.path.isdir(mod_dir):
        shutil.rmtree(mod_dir)
    content = os.path.join(mod_dir, 'content')
    os.makedirs(content)
    files = [(redfur_rel, out_bytes)] + extra_files
    src_bundle = os.path.join(ROOT, mod['bundle'])
    ents = {e.name: e for e in bundle_entries(src_bundle)}
    bufs = []
    tied_comp = None
    if tied_geo:
        import template
        _C = json.load(open(os.path.join(HW, 'chars', a.cfg + '.json'))) if os.path.exists(os.path.join(HW, 'chars', a.cfg + '.json')) else {}
        # the hair's own card mesh: the entry of the fur's component (else the first 'hair' part, else the first)
        _hc = [m for m in (D.get('hair_cards') or []) if m.get('path')]
        cards = ([m['path'] for m in _hc if m.get('name') == D.get('comp')] or [m['path'] for m in _hc if m.get('part') == 'hair']
                 or [m['path'] for m in _hc])
        card_mesh = cards[0] if cards else None
        tied_comp = (D.get('comp') or os.path.basename(redfur_rel)[:-len('.redfur')]) + '_tied'
        tied_rel = redfur_rel[:-len('.redfur')] + '_tied.redfur'
        # the dangle rig(s) the hair entity imports (CDyngResource): add_bones checks appended bones against them
        from cr2w_reader import CR2WFile
        dyng_rels = []
        for w in mod.get('w2ent', []):
            for im in CR2WFile(bundle_read(src_bundle, ents[w])).imports:
                if im.get('path', '').lower().endswith('.w3dyng') and im['path'] not in dyng_rels:
                    dyng_rels.append(im['path'])
        t_bytes, t_changed = tied_fur_bytes(out_bytes, tied_geo, tied_spec.get('look'), tied_spec.get('skin'), card_mesh, log,
                                            a.w3_keys, dyng_rels)
        files.append((tied_rel, t_bytes))
        log('tied redfur: %s, %d bytes, %d guides / %d faces, not simulated%s' % (
            tied_rel, len(t_bytes), len(tied_geo['guides']), len(tied_geo['F']), '; look: ' + ', '.join(t_changed) if t_changed else ''))
        if not card_mesh:
            raise SystemExit('tied: the build has no vanilla hair card mesh (desk.json hair_cards), which the second fur '
                             'component needs for its empty card fallback')
        fb_rel = card_mesh[:-len('.w2mesh')] + '_empty.w2mesh'
        if fb_rel in ents:
            files.append((fb_rel, bundle_read(src_bundle, ents[fb_rel])))
        else:
            w_, b_, _st = template.subset_mesh(card_mesh, lambda c_: np.zeros(c_['nv'], bool))
            files.append((fb_rel, w_))
            bufs.append((fb_rel + '.1.buffer', b_))
        template.OUTER_ONLY = bool(_C.get('template_outer_only'))
        template.DROP_FLAT = bool(_C.get('template_drop_flat'))
        template.FLAT_COMP = _C.get('template_flat_comp')
        template.FLAT_NULL_FURS = tuple(_C.get('template_flat_null_furs', ()))
    for w in mod.get('w2ent', []):
        wd = bundle_read(src_bundle, ents[w])
        if tied_comp:
            main_comp = tied_comp[:-len('_tied')]

            def _has(name):
                try:
                    template._find_mesh(CR2WDoc.parse(wd), name)
                    return True
                except KeyError:
                    return False
            if _has(tied_comp):
                log('tied: %s already has the component %s' % (w, tied_comp))
            elif not _has(main_comp):
                log('warning: %s has no component %s: the tied fur is not attached there' % (w, main_comp))
            else:
                wd = template.add_fur_component(wd, main_comp, tied_comp, tied_rel, fb_rel)
                log('tied: %s + fur component %s -> %s' % (w, tied_comp, tied_rel))
        files.append((w, wd))
    _meshes = [n for n in ents if n.endswith('.w2mesh')]
    if _meshes:   # 2026-10-16 note only: beard builds' eyebrow subset meshes (+ buffers) are not repackaged here
        log('note: the release mod also has %d mesh(es) not in this dev export (%s); the pipeline build '
            '(studio_to_config -> HairLab / hairpipe build) ships them' % (len(_meshes), ', '.join(os.path.basename(m) for m in _meshes)))
    bundles = [write_legacy_bundle(os.path.join(content, 'blob0.bundle'), files)]
    if bufs:
        bundles.append(write_legacy_bundle(os.path.join(content, 'buffers0.bundle'), bufs))
    write_legacy_metadata_store(os.path.join(content, 'metadata.store'), bundles)
    chk = {e.name: e for e in bundle_entries(os.path.join(content, 'blob0.bundle'))}
    for rel, data in files:
        assert bundle_read(os.path.join(content, 'blob0.bundle'), chk[rel]) == data, rel
    with open(os.path.join(mod_dir, 'INSTALL_INSTRUCTIONS.txt'), 'w') as fh:
        fh.write('Witcher 3 HairWorks mod: %s (Desktop Groom Studio export, %s, tag %s)\n\n'
                 '1. Copy the "%s" folder into your Witcher 3 "mods" folder.\n'
                 '2. If mods\\%s already exists, replace it. Do not keep two folders that ship the same character\n'
                 '   (the one whose name sorts first wins).\n' % (a.mod, a.cfg, a.tag, a.mod, a.mod))
        if a.release:
            K = hwcore()
            req = K.required_version()
            fh.write('3. %s\n   Install it too (folder %s): the game will refuse to start without the Core (script\n'
                     '   compilation error "%s ... not found").\n'
                     % (K.requirement_line(req, ascii=True), K.CORE_MOD, K.REQUIRED_FN))
            fh.write('4. %s\n' % K.gc_requirement_line(ascii=True))
    if a.release:
        meta = K.write_release_files(mod_dir, a.mod, req, dict(config=a.cfg, tag=a.tag, exported_by='Hairwork Studio'),
                                     salt=(a.cfg, a.tag))
        log('release: %s (%s)' % (K.requirement_line(meta['requires_core'], ascii=True), meta['core_check']))
    zp = os.path.join(out_dir, '%s_%s.zip' % (a.mod, a.tag))
    with zipfile.ZipFile(zp, 'w', zipfile.ZIP_DEFLATED) as z:
        for dp, _, fns in os.walk(mod_dir):
            for fn in fns:
                full = os.path.join(dp, fn)
                z.write(full, os.path.relpath(full, out_dir))
    # pipeline config proposal (same keys as any config: edits + look.extra_set)
    C = json.load(open(os.path.join(HW, 'chars', a.cfg + '.json'))) if os.path.exists(os.path.join(HW, 'chars', a.cfg + '.json')) else {}
    C = copy.deepcopy(C)
    C.pop('lab', None)
    char = D.get('character') or a.cfg.split('_')[0]
    # hairstyles (2026-10-11): a build of another hairstyle than the default ("style" config key, kept in the proposal)
    # names its files <char>_<style>_<tag>; the variant to make from it is <char>_<style>_l<round>_<tag>
    if (C.get('style') or 'default') != 'default':
        char = '%s_%s' % (char, C['style'])
    edits_name = '%s_%s.json' % (char, a.tag)
    if edits.get('ops'):
        C['edits'] = edits_name
    lk = C.setdefault('look', {})
    xs = lk.setdefault('extra_set', {})
    for path, (hint, value) in look.get('set', {}).items():
        typ = resolve_type(doc, ch, path.split('.'), hint, value, lambda *x: None, a.w3_keys)
        if typ == 'Color' and isinstance(value, list) and len(value) < 4:
            value = list(value) + [255] * (4 - len(value))     # as encode() writes it into the exported redfur
        if typ:
            xs[path] = [typ, value]
    if a.release:
        C['core'] = True        # pipeline release mode (hairpipe build --release): writes the Core requirement script too
    if tied_geo:
        C['note_tied'] = ('tied hair (Studio, %d guides / %d faces in a second not simulated fur %s): not a pipeline key yet '
                          '(the pipeline equivalent is studio_geo.frozen_fur with presplit); the mod above carries it'
                          % (len(tied_geo['guides']), len(tied_geo['F']), tied_comp))
    if a.stiffness:
        C['note_stiffness_map'] = 'painted stiffness map: not a pipeline key yet; the mod above carries it'
    if b_edits.get('ops') or b_look.get('set'):
        C['note_beard'] = ('beard fur edits (Studio Beard mode, %s): not pipeline keys yet (beard.py builds the beard from '
                           'its "beard" config keys); the mod above carries them' % os.path.basename(a.beard_edits))
    C['note'] = 'Desktop Groom Studio export of %s (tag %s). Rename to a NEW variant name %s_l<round>_<tag>; copy %s to tools\\hairworks\\edits\\%s.' % (
        a.cfg, a.tag, char, os.path.basename(a.edits), edits_name)
    if look.get('material_config_keys'):
        C['note_material'] = 'material preset %s, pipeline keys: %s' % (look.get('material_preset'), json.dumps(look['material_config_keys']))
    cp = os.path.join(out_dir, '%s_%s_config.json' % (char, a.tag))
    json.dump(C, open(cp, 'w'), indent=2)
    log('mod: %s\nzip: %s\nconfig proposal: %s' % (os.path.relpath(mod_dir, ROOT), os.path.relpath(zp, ROOT), os.path.relpath(cp, ROOT)))


if __name__ == '__main__':
    main()
