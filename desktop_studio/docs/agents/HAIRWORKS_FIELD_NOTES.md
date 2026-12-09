---
name: witcher3-hairworks-field-notes
description: Field-tested rules for building Witcher 3 (next-gen, path-traced) HairWorks hair with Hairwork Studio - tracing a groom from the vanilla hair cards, buns and updos as a frozen second fur, bun bobbing on a dangle bone, loose strands and curls that hold, nape hairs, colour maps for path tracing, and what the Studio preview cannot show. Use before building or tuning any HairWorks groom, especially tied hairstyles.
---

# Witcher 3 HairWorks field notes

Buns, frozen furs, bobbing, curls, path-traced colour: what worked in the game and what did not.

These notes come from four hair mods built with [Hairwork Studio](https://www.nexusmods.com/witcher3/mods/13996) 0.5.0 (driven headless by an AI agent through its MCP / `hws.py` interface) and tested by a player in the game with path-traced HairWorks hair on an RTX 5090:

| Mod | Style | Nexus |
|---|---|---|
| Ciri | bun, two furs, bun bobs on a dangle bone, white + grey colour variant | [16083](https://www.nexusmods.com/witcher3/mods/16083) |
| Yennefer | long wavy hair traced from the vanilla locks | [16092](https://www.nexusmods.com/witcher3/mods/16092) |
| Priscilla | long hair under a beret, traced from the vanilla locks | [16093](https://www.nexusmods.com/witcher3/mods/16093) |
| Triss | vanilla bun style, two furs, curls beside the face, nape hairs, own red colour maps | [16094](https://www.nexusmods.com/witcher3/mods/16094) |

Every rule below cost at least one in-game test round. Where a number is given it was measured in the Studio or in game screenshots; "approved" means the player accepted it in game. Nothing here is NVIDIA SDK material; parameter names are the ones the Studio shows.

Read the Studio's own agent skill first (`desktop_studio/docs/agents/SKILL.md`): setup, hard rules (never ship game files, never commit SDK material, save under new names, no real mouse / keyboard input).

---

## 1. What the Studio preview cannot show

The Studio is the only fast feedback loop, so know where it differs from the game.

| The Studio shows | The game does | Consequence |
|---|---|---|
| Strand lengths stay exact in motion | Soft control points (CVs) hidden in a short tail stretch 20-30 cm in fast animations | Never hide soft CVs. Use a frozen fur (section 3) |
| One simulated fur | A mod can have several furs per entity | Two-fur mods are checked by geometry and in game only |
| Soft renderer | Path tracing is sharp | Blunt lock ends, tufts, thin floating locks are obvious in game close-ups |
| Thin strands | Loose hair comes out 2-3 times thicker and denser | Never judge width or coverage in the Studio. Calibrate on an in-game frame |
| No dangle rig | Dangle bones move skinned hair | Bun bob cannot be previewed |
| Colour tint weak, neutral | The path tracer is warmer and strengthens a tint | Calibrate colour maps on screenshots (section 9) |
| `inertiaLimit` is passed to the HairWorks runtime like the other values, but we saw no effect of it in the preview | Used by the game | Keep the vanilla 0.15 |
| Applies the fur's density texture | Same | An inherited density texture thins a re-traced groom at random (section 11) |

Two things the Studio gets RIGHT and you should trust: the settled shape under gravity (what hangs straight in the Studio hangs straight in game), and guide / collider geometry.

Symptom reading: a frame-rate drop together with visibly MORE hair during an animation is stretching strands, not density.

When you report a build, say which points were only tested in the Studio.

---

## 2. The method: trace the groom from the character's vanilla hair cards

The reference is the game's own hair-card mesh, not an older groom and not hand-made shapes. Parting, sweep, waves, volume and length then come out like the original.

Engine facts that force this: in path tracing the game ignores `waveClump`, and the close-up hair count follows `detailLODDensity` (not `density`): a fixed number of hairs per growth face, each a blend of the face's three guides. So the shape has to be in the guides.

1. Load the vanilla hair `.w2mesh` (LOD 0), weld vertices by position. Connected components are the locks. Weld first: UV-split pieces are useless.
2. Hair direction per triangle = dP/dv from the card UVs. Check it is coherent (neighbours agree, most point down) before trusting it.
3. Streamlines from each lock's root edge to its tip edge, several across the lock's width.
4. Rate each lock's visibility (z-buffer from many directions). Visible locks get two guide layers and dense spacing, buried ones a single strip.
5. Build guides from the streamlines: continue roots back into the scalp, push CVs out of head and body, add a thin hugging cap on the cranium, a deeper second layer under big sweeps. Faces only inside a lock.
6. Compare against the vanilla cards from ~16 cameras with the scalp overlay: where the groom shows skin that vanilla hides, add faces from EXISTING guides (greedy, most hole pixels first). Then prune redundant buried faces.
7. Physics for a set style: measure settled vs authored shape, then move the REST shape until the SETTLED hair lands on the target (gravity pre-compensation). Needs `tipStiffness` high (0.8): limp tips cannot be compensated.
8. Before showing anything: hair inside face / body at wind 1 and wind 4, head width vs vanilla, hole check, sheets next to vanilla from all sides, a motion sheet.

Things that only look like options:

- A bun or knot cannot be traced from cards. The cards end in the air and hide it with texture (section 4).
- Hand-built locks never matched and left holes.
- Card-traced tied hair carries the cards' volume: 25-35 mm off the skull on Triss (21.7 cm wide hair on a 17.1 cm head). Squeeze it radially towards the skull on a spherical grid (14 mm at the sides, 19 mm on top worked). Gradient descent on a distance field does not converge around the ears.

---

## 3. Tied hair, buns, updos: the frozen fur

**Rule: hair that must not move goes into its own fur with simulation off. Never simulated hair made "stiff", and never soft CVs hidden in a short tail.**

What went wrong first: stiffness runs by CV index, so the tied strands kept their shape in the first CVs and the spare soft CVs were crumpled into the last 3-14 mm. At rest and in walking that held. In a fast animation (crouch, get up) the game left those CVs behind, they stretched to 20-30 cm, about 1300 faces of stretched hair hung over the face and the path-traced frame rate fell to a few frames per second. The Studio's motion test showed 0.1 mm.

What works (approved: "performance is 100% fixed"):

- Split the finished groom into two furs with the same look:
  - loose fur: only the strands that should move, simulated, with the colliders;
  - tied fur: everything else, `physicalMaterials.simulation.simulate` = 0. It is skinned to the head, cannot lag, stretch or collapse and costs no simulation.
- The entity gets a second `CFurComponent` (the Studio's `template.add_fur_component`), in the outer component table AND in `flatCompiledData`. Any entity edit must be made in both.
- Check after the build: both furs together equal the Studio groom (every guide used once, same faces), every sphere and guide bone exists in the hair's dangle rig.
- In the frozen fur all CVs are free for shape. Spread them evenly and use the last ones for a 1.5-4 cm tip zone (section 5).
- Judge frozen hair in the Studio's rest pose (simulation off).

Plan new tied styles (buns, braids, updos) as a frozen fur from the start.

In the Studio (tied hair, `AGENT_GUIDE.md` "Tied hair"): mark the guides tied (agent step `tied`, MCP `studio_tied`); the export does the split, the second fur component and the entity edit. Tie whole locks: a face that joins tied and loose guides stays simulated (`mixed_faces`). The two bun mods above were built with stand-alone scripts before that feature existed; the export reproduces their furs (Ciri field by field, Triss's bun weights on every guide).

---

## 4. The bun

- Wind ONE thick rope on a sphere and shingle the strands so both ends of every strand are inside. A thin even coil reads as a snail shell: make it thick, twisted and uneven.
- Carry the locks that end near the bun into it. Without a collar the nape shows and locks that end below the bun look cut.
- Clumping on diverging guides renders as curly ribbons. Keep `clumpScale` low on a bun.

### Bobbing without simulating hair

HairWorks only simulates strands, but a frozen fur is skinned, and the fur hangs on the hair's dangle component.

1. Read the hair's dangle rig (`<hair>.w3dyng`: node names, parents, distances, links) and the vanilla hair mesh's bone weights. Most bun hairstyles have one or two bun bones (Ciri: `dyng_hair_c_01`; Triss: `dyng_hair_g01`, `dyng_hair_f01`).
2. Add the bone to the tied fur's bone tables (bind matrix from the vanilla hair mesh; keep existing entries byte-identical).
3. Give ALL bun guides the same blend, e.g. head 0.6 / bun bone 0.4. One weight set for the whole bun = one common transform: it moves as one piece and cannot deform or collapse.
4. Tune only the weight. The speed of the bounce belongs to the game's rig.

Approved weights: Ciri 0.4 (vanilla's cards use about 0.4 there). Triss 0.4 on two bones was "too quick and unnatural" and 0.15 was accepted. Weight 0 = static. Vanilla furs do the same (trophy furs hang fully on a dangle bone).

In the Studio: `tied` step `bone` + `w` with `where` on the bun guides. Two bun bones = two entries of w/2 on the same guides (they share one budget: head 1 - w). Not previewed: the Studio skeleton has no dangle bones.

---

## 5. Lock ends and thin locks

Width, wave, root-to-tip colour, the stiffness curves and `lengthNoise` all run by CV INDEX, not by length.

- A strand whose last CVs are crumpled into a few millimetres ends in a blunt cut with a frizzy tuft. Path tracing shows it.
- Give every tied strand a tip zone (last 1.5-4 cm, CVs evenly spread) so it thins out over centimetres.
- A lock end must finish UNDER other hair: run onto and under a longer neighbour of the same lock, or dive into the hair below (to about 3 mm under its surface). Equal-length neighbours close up to a point.
- A thin one-line lock must lie on the hair under it, not bridge a valley (a 9 mm arch was visible).
- Measure it: count exposed lock ends that end under other hair (169 of 171 on the approved Ciri). Pictures alone are not enough.
- Trace a reported spot back to its guides with close-up cameras before changing anything. Twice the "spot" was something else.

---

## 6. Loose strands beside a tied style

Five in-game rounds were rejected before this held.

- **Use the character's own vanilla loose strands, traced.** Every invented construction failed in game as "random", "weirdly extra attached", "not part of her hair": twisted tubes, loose bundles, thin wisps rooted on the temple, strands that "slipped out" of the combed hair, a fur of stray flyaway hairs.
- **No stray-hair fur.** Single flyaway hairs from a low-density fur render as thick wavy tufts all over the head.
- **Lay them on top of the combed hair.** Sharing its layer clips. Keep at least ~4 mm to every tied guide from 2.4 cm after the root. Strands rooted on skin under a combed sweep come out through it: drop those.
- **CV layout:** the first 5-6 CVs are the part lying on the head, the rest is the hanging part. With stiffness curve X = Y = 1 the lying part is pinned.
- **Thickness:** three guides side by side at hair width 1.5 render as a flat opaque slab ("dreadlocks"). The approved loose look is finer and sparser than the head hair: width 0.85, density 0.75, clump 0.1 (noise 0.8), lengthNoise 0.55, waveScale 0.2.
- HairWorks waveness is not curl. waveScale 1.5-3 gives frizz clouds through the face, and above ~0.2 loose strands look crimped. Curl is guide geometry (section 7).
- More moving hair = longer strands, not more places around the face.
- Loose strands get their own look in their own fur. The tied fur keeps its look.

---

## 7. Curls that hold and still move

Measured on the loose strands alone (20 CVs, curl = RMS of the free CVs around their own line, settled / authored; wind strength 4).

**What holds a shape against gravity**

| Setting | Curl kept | Note |
|---|---|---|
| `tipStiffness` 0 - 0.1 | 60 % | reads as straight, whatever the curves say |
| `tipStiffness` 0.8, strength curve tip .45 | 79-86 % | lively |
| ... tip .55 | 92 % | 5 mm wind motion |
| ... tip .6 | 95 % | nearly rigid |
| ... tip .75 and up | 100 % | frozen, no motion in wind 4 |

- `tipStiffness` is the switch and saturates above ~0.5.
- The stiffness curve values in the free part hardly matter. `bendStiffness` 0 or `rootStiffness` 0 make it worse. Low `massScale` helps a little but is the "floaty" zone.

**Where the strand starts to move** is the strength curve's second value (at one third of the CVs), not the tip value.

| Strength curve | CV 5 (lying) | CV 8 | CV 11 | CV 14 | tip |
|---|---|---|---|---|---|
| 1 / 1 / .65 / .45 | - | 0.1 mm | 2.6 | 10 | 27.6 |
| 1 / .8 / .45 / .5 | 0.5 mm | 4.7 | 16.1 | 26.7 | 29.4 |

The first was "unmoveable until pretty much the end" in game. The second is approved. A second value of .6 already moves the lying part.

**Approved loose-curl look (Triss):** stiffness 1, stiffness curve 1 / 1 / .4 / .2, strength curve 1 / .8 / .45 / .5, tipStiffness 0.8, bend curve all 1.

**Curl geometry that worked:** one tress per vanilla strand card; common axis turning straight down within 2 cm of where it leaves the head; helix radius 9.5 mm, pitch 3.8-5.2 cm, mirrored per side; the card's strands wind side by side with small phase offsets, own lengths 72-100 %, gathering to a point. Curls look shorter in game: author them about 20 % longer than you want them to read.

---

## 8. Loose hairs at a hairline (nape)

Player's rule after seeing drafts: no separate strands at the neck, only loose single hairs as on a real bun. Real reference photos show short baby hairs along the hairline and a few long thin wisps (5-10 cm) at the sides, slightly wavy.

- The hairs of a growth face blend its three guides. So make faces whose guides are very DIFFERENT: one long leader (3-9 cm, longest at the sides) plus fuzz guides (0.6-1.4 cm). Most hairs come out as baby hairs, a few as long wisps. Overlap such faces along the hairline (6 faces, 18 guides, about 120 hairs).
- What failed: curled tendrils (settle to straight dashes, "separate strands"); small faces of similar guides (tufts); a connected strip of similar guides (an even comb, like a glued-on fringe).
- Space the CVs evenly on short hairs. They then sit in the stiff first third of the curves and hold.
- Each leader: a few mm along the skin, then down with sideways drift, lift off the neck, soft S-wave (2-5 mm amplitude, 5-9 cm wavelength).
- Neck colliders can stand 16 mm off the skin at the sides of the nape. Route the hairs outside the nearer of body and collider surface, smooth, then cut to length.

---

## 9. Colour in the game's path tracing

What the path tracer uses of a fur's look (Studio `AGENT_GUIDE.md`, `game_accurate`):

- Specular values, `diffuseHairNormalWeight`, `ambientEnvScale` and the shadow values do nothing.
- A fur without colour textures looks like plastic. With root / tip colour maps set, the scalar root / tip colours do not tint: the colour is the map texel x `textureBrightness`, ONE texel per hair at its growth UV.
- So depth and realism are painted into the maps; the tracer adds the real shadowing. Recipe: a darker root map than tip map; fine + medium + coarse noise through a 5-stop ramp for hair-to-hair and lock-to-lock variation; about 4 % pale highlight strands. Give the guides real UVs spread over the map.
- Root-to-tip blend: `rootTipColorWeight` above 0.5 biases towards the tip map, the falloff is the width of the transition. 0.78 / 0.2 is nearly all tip map. 0.7 / 0.35 gives a soft darker root (full tip colour from about 46 % of the strand).
- Reference a vanilla map by its game path, or ship your own art. Never bundle game textures.

**The game is warmer than the Studio and strengthens a tint.** Calibration from screenshots (linear R/B of the tip map -> lit hair in game; brushed steel in the same frame measured 0.8-0.95):

| Map R/B (sRGB tip mean) | In game | Reads as |
|---|---|---|
| 1.20 (113,110,104) | 1.6 | warm dark ash blonde |
| 1.08 (130,128,126) | 1.33 | ash blonde in sun, greige in shade |
| 0.90 (126,129,132) | 1.21-1.24 | ashen grey (approved) |

Neutral maps come out cream. Grey needs a map slightly on the blue side. In the Studio that map looks blue-silver. Brightness: a tip mean of 150 is white hair, 113 is already mid-dark.

A colour variant is the same fur with only the colour keys and two textures changed. Check that nothing else differs, and ship it as an optional file with the same mod folder name.

HDR screenshots (16-bit PQ PNG) must be tone-mapped before measuring or publishing; common 8-bit image loaders silently drop the range.

---

## 10. Physics words -> values

- "Floaty", "underwater", "slow when walking" = hair too light or too much drag. Never lower `massScale` to hold a style. Long hair that was approved: mass 22, damping 0.07, wind 3, stiffness 0.8, stiffness curve 1 / .62 / .36 / .32, strength curve 1 / .67 / .47 / .45, tipStiffness 0.8, rest shape gravity-compensated.
- The stiffness curves act as if measured against the LONGEST guide. A few overlong guides change every strand. Trim them.
- Strand ripple (`waveScale` 1.3) widened a head by ~6 mm per side. Use ~0.6 when the waves are already in the guides.
- The player disliked hair blown across the face: `windScaler` 3-4 with heavy hair.
- `stiffnessBoneEnable` 1 makes stiffness-curve tests inconsistent. Off = consistent.
- Path-traced strand look that was approved for head hair: width 1.5, root scale 0.34-0.48, tip scale 0.14, clump 0.1-0.2, lengthNoise 0.2, spline multiplier 2, `detailLODDensity` 0.85. Thick untapered strands look like clay ribbons with chopped ends.

---

## 11. Colliders, density, cost

**Colliders**

- Our builds put them only on bones of the hair's dangle rig, the rig the fur is skinned to. Some rigs have only the head and the dangle chains: then we had no torso collision at all. Not verified as a general rule: the All In One furs carry `l_shoulder` / `r_shoulder`, which are not nodes of e.g. Ciri's dangle rig, and whether colliders on such bones act in game has not been checked by either side.
- Fit them to the actual head. A head-replacer mod moved the skin 20-28 mm away from inherited ear spheres, which pushed tied hair.
- Check the distance of the skin to the collider union, not only "hair inside body" counts: hair resting in a groove between two spheres sits on a collider and still lies centimetres under the skin (neck-to-shoulder groove, nape strip).
- When the capsule budget is full, re-link existing spheres instead of adding new ones.

**Density textures**

- All-in-one furs often use a vanilla hair-card atlas alpha as density texture. On a re-traced groom with new UVs it removes hair at random (one rebuild lost about two thirds). Remove it and set the density yourself.

**Cost in path tracing**

- Close-up load is about: growth faces x 32 x `detailLODDensity` x vertices per hair, with vertices per hair = (CVs - 1) x spline multiplier + 1. The approved bun grooms sit at 1.3-1.4 million; long hair at 0.75 million.
- Cost comes from faces, not guides. Slivers render as dense bundles, oversized faces as sparse speckle.
- A frozen fur costs no simulation, only drawing.

---

## 12. Process that held up

- Previews next to vanilla (all sides, close-ups, motion) and a yes from the player before installing a new STYLE. Follow-up fixes on an approved style go straight in.
- One proven diagnosis per install. A guessed fix (`inertiaLimit`) cost a full test round. If the cause is not proven, say so.
- When a version fails because it "does not belong", go back to the last version the player liked and change one thing.
- One screenshot is not a measurement. A windy frame was misread as "the game holds the authored shape" and a version was shipped on it.
- Post-process an approved groom when only details change (roots, faces and UVs stay, so later split / skinning steps still match).
- Install: build in an output folder, back up the live mod, check file hashes, copy the whole folder, check again. Never hand-swap single files inside an installed mod. Never while the game runs.
- A helper script that prepares a Studio project must stop if the project did not open, or its edits land on whatever is open.
- Editing a `.redfur` array: append raw bytes so existing entries stay byte-identical (a decode / re-encode round trip rounds floats).
- A script that hides vanilla parts is compiled at game start. A syntax error stops the game. Keep the backup.

---

## 13. Checklist before you call a tied hairstyle done

- [ ] Tied hair and bun in a frozen fur, loose strands in a simulated fur; both furs together equal the previewed groom
- [ ] No segment under 1 mm, no soft CVs hidden in a tail
- [ ] All sphere and guide bones exist in the hair's dangle rig
- [ ] Bun guides share one weight set
- [ ] Exposed lock ends finish under other hair (counted)
- [ ] Loose strands are the vanilla ones, lifted on top of the combed hair, judged in the SETTLED render
- [ ] `tipStiffness` and strength curve chosen from the tables in section 7
- [ ] Colour maps set, tint calibrated against an in-game frame
- [ ] No inherited density texture
- [ ] `inertiaLimit` 0.15
- [ ] Hair inside face / body at wind 1 and 4
- [ ] Report lists what only the game can show: two furs together, bob, thickness, colour, stretching

---

## 14. Sharing limits (as of December 2026)

A community hair pack (`Witcher3-HairworkCommunity`) holds baked geometry, look values, colliders and a per-guide stiffness map. With tied hair (Studio issue 2) it also carries the tied-guide mask (`frozen`), look values of the tied fur (`frozen_params`) and bun bone weights (`skin`), so a two-fur bun style fits a pack. Still outside a pack: own colour textures (reference a vanilla map by game path instead), scripts that hide vanilla parts, and a different groom per outfit (Triss's DLC outfit has the hair pressed under a brooch: two fur pairs in the built mod).

Credit: made with Hairwork Studio. Hair rebuilt from each player's own game files; no game files or NVIDIA SDK material are part of these notes.
