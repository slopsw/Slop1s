# Sources and provenance

- KartLibrary source: https://github.com/xpoi5010/Kartrider-File-Reader (GPL-3.0).
  Local reference: `evidence/scenario/reference-reader/src/KartriderLibrary`.
  Object and field tokens, class Adler-32 seed 0, UTF-16 string framing,
  Relement/mesh/property/controller layouts were cross-checked against this source.
  Its encode methods are incomplete and were not reused as a complete serializer.
- Local preserved client memory: `evidence/phase2/client-memory.bin`.
  Read-only disassembly established missing layouts: WireProperty, ToonProperty,
  FogProperty, MorphTontroller, CharSequence, ReToonSkinned, ReCharacter,
  TrackObject/To* objects, and four stock/item tables.
- Decoder addresses in this particular memory image (not portable offsets):
  WireProperty 0x6B3FA0, ToonProperty 0x6B36B0, FogProperty 0x6B0280,
  MorphTontroller 0x6A4A70 (frames 0x6A4F00), CharSequence 0x6D4E30,
  ReToonSkinned 0x6BC400 (skin 0x6BC900), ReCharacter 0x6D6F10,
  ToRoad 0x6E13A0, ToMinimap 0x6E3340, ToBlackPlane 0x6E0490,
  TableStockCard 0x41A600, TableStock 0x41B240,
  TableStockItem 0x41BE70, TableItem row 0x41CD40.
- VT-Tuzki reference: https://github.com/VT-Tuzki/kartrider_model_1s_to_obj
  (MIT; local research copy under `SlopToolsTests/references`, license retained).
  Consulted as an additional reference; its module scanning and OBJ converter are
  not used by Slop1s's structural reader/writer.

Slop1s is distributed under GPL-3.0, with LICENSE alongside the source.
Game assets and the memory image are local test inputs, not part of the tool's
redistributable source or executable package.

## 2026-11-07 compatibility follow-up

- Native vector/scale interpolation-5 dispatch: 0x6A8760 -> dispatch table
  0x8146B8 -> 0x6ACCD0; base key reader 0x6A8C10.
  The decoder reads one base key and exactly three scalar channels; the outer
  allocation count does not determine the number of channels.
- The legacy-v1 profile was reconstructed from the complete surviving
  `effect/smoke/effect.1s` stream and validated by full bounded parsing, byte-identical
  serialization and edited-transform regression tests. Its additional reserved
  word is retained without a claimed semantic interpretation. This is not a claim
  that the modern client's native decoder directly supports that older layout.
- Read-only reproduction helper: `SlopToolsTests/research_native.py`.
- Latest reports: `SlopToolsTests/reports/2026-11-07/`.

## Typed scalar keyframes

- Float key readers: base time/value `0x6A9190`, cubic extra slopes
  `0x6A9A30`, mode-2 three extra floats `0x6A9FE0`. Runtime allocation
  sizes include object overhead and must not be used as disk strides.
- Corroborating local source: `FloatKeyframeData.cs` in the retained GPL
  reference reader. Mode-2 coefficients retain neutral names until evaluator
  semantics are confirmed. Native excerpts and corpus audit are retained in
  `format_research/evidence/`; remaining work is in `format_research/STATUS.ko.md`.

## Typed skin records

- Native array reader `0x6BC900`: disk strides 36/12/20/100, bulk reads.
- Weighted bounds `0x6D3720`: two u16 bone indices at +24, float weights
  at +28/+32; second influence is conditional on its weight.
- Retained hierarchy block `0x6CDD6F` onwards: parent u16 at +96,
  hierarchy byte +98 and deformation byte +99; two 48-byte transforms.
- Retained render block `0x6CE55C`: UV +0 is a linked skin vertex index,
  UV +4/+8 are texture coordinates. Outline reader `0x6CE8D0` uses face
  +6/+8/+10 as neighboring face IDs, with 0xFFFF as a boundary sentinel.
- Native excerpts, the corrected hypothesis report `skin-invariants-v3.json`,
  and full corpus recheck `typed-skin-corpus-audit.json` are under
  `format_research/evidence/`. Earlier failed hypotheses remain explicitly
  superseded; no enforcement of weight normalization or reciprocal adjacency.

## Remaining typed keyframe layouts and native dispatch

- Reproducible six-type table: `research_keyframe_dispatch.py`; retained output
  is `format_research/evidence/keyframe-dispatch/dispatch.json` and sibling
  per-function excerpts. Type 3 is color; type 5 is Int. Int mode 2 is not
  registered, and Int modes 0/1 retained by the tool are unverified assumptions.
- Vector readers: base `0x6A8C10`, cubic `0x6ABF00`, mode-2 `0x6ACA50`.
  Rotation base `0x6AA5D0`, mode-2 `0x6AB3D0`; rotation mode 0 delegates
  to the base without reading the additional runtime-derived fields.
- Color base `0x6ADE50`, cubic `0x6AE3C0`, mode-2 `0x6AEA90`.
  Visibility reader `0x6AD480` reads time then one byte. Int array reader
  `0x6AD790` reads time and a four-byte value; the step evaluator returns
  the value in EAX rather than converting a float.
- Keyframe field order is exposed through `Slop1s/format-schema.json` and the
  `format-schema --json` command. This is a partial binary specification,
  separate from the CLI command schema. Interpolation formulas are not claimed
  as verified merely because field read order is known.

## Native class registry and extension profiles

- Generator: `SlopToolsTests/research_native_classes.py`. It validates the fixed
  image SHA-256, one registration/factory pattern, constructor vtables and RTTI
  names. Verified output: `format_research/evidence/native-classes-verified/`.
  It finds 408 entries; this is not proof that no other registration path exists.
  Network/UI/audio registrations do not prove occurrence in 1S resource files.
- Portable inventory: `Slop1s/native-classes.json`; `classes` paginates native
  evidence and current parser support without needing the memory image.
- ReHeadBand inherits `0x61F7A0`; ReSandEffect inherits `0x642710`;
  ReBalloon inherits ReToonRigid reader `0x6BB490`.
- ReParticleEmitter `0x6BA5D0`: common render base, word, optional controller
  via the same wrapper `0x6BC640` used for skinned controllers.
- PathTontroller `0x6A3CB0`: time header, optional vector and scalar shared
  keyframe fields, 21-byte tail. Earlier optional-object interpretation and
  its nested-PRS synthetic fixture were incorrect and are superseded.
  Vector `0x6A1F40 -> 0x6A2080 -> 0x6A24C0 -> 0x6A8760` and scalar
  `0x69FDD0 -> 0x69FE70 -> 0x6A0090 -> 0x6A9330` both use field reader
  `0x402670` (AA27/BB27), not the object reader (AA47/BB47).
  Disassembly and input image hash: `format_research/evidence/path-shared-fields-native.txt`.
  ParticleTontroller `0x6A72B0`: time header and 88-byte non-memory-order tail.
  Helper `0x4EF630` delegates to the 16-bit stream reader. Raw word semantics
  remain neutral pending analysis of the runtime evaluators.
- TontrollerGroup uses NamedObject reader `0x506FB0`, not Tontroller timing.
  SceneEffectParam/SceneEffect/SceneEffectManager/MotionBlurParam/MotionBlur/
  BasicRenderScenario/SmoothSequence inherit the no-body Object decoder
  `0x687CD0`. This is a vtable observation, not a guess from class names.
- Presence byte semantics: Relement `0x61F8CE` and PathTontroller `0x6A3CE6`
  test against zero. The parser preserves noncanonical true bytes; generated
  tests cover 2/128/255. The original actual corpus contained canonical values.
- The 14 new profiles have native/synthetic evidence only and reject forced
  legacy-v1. Existing real-corpus coverage is reported separately from support.

## Scalar evaluation evidence

- Float segment modes 0/1/3: `0x6A9820`, `0x6A8F80`, `0x6A9590`.
  Whole-curve selection: `0x6A9460`, runtime array helpers `0x4AD560` /
  `0x48F370`, dispatch `0x6A9370` / `0x6AF4F0` and table `0x814598`.
  This is the evaluation table, distinct from the disk-reader dispatch table.
- `SlopToolsTests/research_scalar_native.py` runs reviewed, hash-pinned local
  math/key-selection code in a separate Windows 32-bit Python process. It
  relocates constant operands and the evaluation table, preserves relative
  calls, sets x87 CW 0x027F, and restores the caller's control word. No game
  process is launched or attached. Production `animation.py` is pure Python.
- `format_research/evidence/scalar-evaluation-native.json`: 3,600 normalized
  segment comparisons, 5,241 stateful synthetic curve queries, 18 queries in
  six scalar streams from the recorded `stage_challenge4/target0.1s`. All
  output float32 bits and curve cursors match. Moderate finite inputs and
  ascending unsigned times are the tested scope; full playback is unproven.
- `scalar-evaluation-disassembly.txt` records the routines against the image
  hash. Cubic B spills to binary32; A remains in the x87 register. Curve
  advancement uses strict unsigned greater-than, so exact-boundary step
  results can depend on the saved cursor. Preview exposes that state.
- Float mode 2 preprocessing is now separately verified below. Controller
  clocks, other value types, exceptional arithmetic and duplicate/descending
  key-time behavior remain open.

## Scalar mode-2 TCB extension

- Disk reader `0x6A9FE0` fills runtime +0x0C/+0x10/+0x14 in order.
  Float data loader `0x6A0090` invokes post-read dispatch `0x6A9390` /
  `0x6AF590`, table `0x814508`, type 0/mode 2 -> `0x6A9C10`.
  Per-key math `0x6A9D40` derives incoming/outgoing at +0x18/+0x1C.
  Evaluator `0x6A9B90` uses these tangents. Native runtime stride is 32,
  while disk stride is 20. Coefficients are identified as tension,
  continuity, bias from their formula roles, not an official field name.
- Mirrored endpoint values are rounded to binary32 and use unit intervals.
  Interior keys use their two unsigned time intervals; the factor 2/(sum)
  is spilled to binary32. Intermediate spills differ between incoming and
  outgoing paths; the implementation preserves that difference.
- `format_research/evidence/scalar-tcb-native.json`: original native routines
  match 2,113 synthetic keys' derived tangent pairs and 6,942 stateful curve
  queries, at x87 CW 0x027F. The same run retains prior 0/1/3 checks and
  actual-resource queries. Real float mode-2 corpus samples remain absent.
- `scalar-tcb-disassembly.txt` records the read/postprocess/evaluate chain.
  Reproduce with `tools/python32/python.exe SlopToolsTests/research_scalar_native.py`.
  No disk field names or parser acceptance constraints were changed.
- `class-coverage.json` is a portable projection of
  `format_research/evidence/path-shared-fields-corpus-audit.json`, including that
  report's SHA-256. `audit_format_corpus.py REPORT --coverage-output COVERAGE`
  reproduces both artifacts for a fresh run without overwriting outputs.
