"""Bounded 1S object-stream parser. GPL-3.0; see SOURCES.md.

The segment tape retains original primitive bytes, including float NaN payloads.
Unsupported classes fail at their exact offset, never become guessed objects.
"""
from functools import lru_cache
import hashlib
import math
import struct
import zlib

_STRUCT_1 = {fmt: struct.Struct('<'+fmt) for fmt in ('I','i','H','h','f','B')}


@lru_cache(maxsize=None)
def _struct_for(fmt, count):
    return struct.Struct('<'+str(count)+fmt)


def audit_bytes(data):
    document = parse(data)
    if encode(document) != data:
        raise ValueError('Roundtrip mismatch')
    return dict(ok=True, layout=document['layout'], objects=len(document['nodes']),
                classes=sorted({n['cls'] for n in document['nodes']}))


class FormatError(ValueError):
    pass


CLASSES = {zlib.adler32(n.encode(), 0): n for n in (
    'Relement ReKart ReTriList ReTriStrip ReToonRigid ReCamera ReBillboard ReCharacter ReToonSkinned '
    'AlphaProperty BackFaceProperty MtlProperty TexProperty ZBufProperty '
    'Tontroller FloatTontroller IntTontroller ColorTontroller VisTontroller '
    'PRSTontroller MorphTontroller TrackContainer KartSequence CharSequence ToRoad ToBlackPlane ToMinimap ToDummy ToMesh ToEventMesh ToItemCube ToLucci ToMovableObject TrackObject TableStockCard TableStock TableStockItem TableItem WireProperty ToonProperty FogProperty '
    'ReHeadBand ReSandEffect ReBalloon ReParticleEmitter PathTontroller ParticleTontroller TontrollerGroup '
    'SceneEffectParam SceneEffect SceneEffectManager MotionBlurParam MotionBlur BasicRenderScenario SmoothSequence').split()}

EMPTY_NATIVE_CLASSES = frozenset(('SceneEffectParam SceneEffect SceneEffectManager '
    'MotionBlurParam MotionBlur BasicRenderScenario SmoothSequence').split())
NATIVE_EXTENSION_CLASSES = EMPTY_NATIVE_CLASSES | frozenset(('ReHeadBand ReSandEffect '
    'ReBalloon ReParticleEmitter PathTontroller ParticleTontroller TontrollerGroup').split())
PATH_TAIL_LAYOUT = (('parameter78','I',1),('parameter7c','I',1),('parameter80','H',1),
                    ('parameter84','I',1),('parameter88','H',1),('flags','B',5))
PARTICLE_LAYOUT = tuple(
    [(f'parameter{o:02x}','I',1) for o in (0x3c,0x40,0x44,0x48,0x4c,0x54,0x58,0x5c,0x60,0x64,0x68,0x6c)]
    + [('flag70','B',1),('parameter74','I',1),('parameter78','I',1),('parameter90','H',1),
       ('parameter7c','I',1),('parameter80','I',1),('flag84','B',1)]
    + [(f'parameter{o:02x}','I',1) for o in (0x98,0x9c,0xa0,0x88,0x8c)])


# Disk records, not the larger native runtime allocations. Unnamed mode-2
# coefficients retain neutral names until evaluator semantics are established.
KEYFRAME_LAYOUTS = {}
for _kind,_fmt,_size in [('float','f',1),('int','i',1),('color','I',1),
                         ('visibility','B',1),('position','f',3),
                         ('scale','f',3),('rotation','f',4)]:
    _base = (('time','i',1),('value',_fmt,_size))
    if _kind == 'visibility':
        KEYFRAME_LAYOUTS[_kind] = {3:_base}
    elif _kind == 'rotation':
        KEYFRAME_LAYOUTS[_kind] = {0:_base,1:_base,2:_base+(('coefficients','f',3),),3:_base}
    else:
        KEYFRAME_LAYOUTS[_kind] = {
            0:_base+(('left_slope','f',_size),('right_slope','f',_size)),
            1:_base,3:_base}
        if _kind != 'int':
            KEYFRAME_LAYOUTS[_kind][2] = _base+(('coefficients','f',3),)


class Parser:
    def __init__(self, data, layout='modern'):
        if layout not in ('modern', 'legacy-v1'):
            raise FormatError('Unknown 1S layout: '+str(layout))
        self.layout = layout
        self.data = data
        self.pos = 0
        self.segments = []
        self.objects = {}
        self.fields = {}
        self.nodes = []
        self.keyframe_streams = []
        self.tagged = data[:2] == b'\xaaG'
        self.depth = 0

    def fail(self, message):
        raise FormatError(f'0x{self.pos:X}: {message}')

    def take(self, count):
        if count < 0 or self.pos + count > len(self.data):
            self.fail(f'truncated data (need {count} bytes)')
        start = self.pos
        self.pos += count
        return self.data[start:self.pos]

    def number(self, name, fmt='I', count=1):
        if count < 0 or count > len(self.data):
            self.fail('invalid array size')
        if count == 1:
            s = _STRUCT_1.get(fmt) or _struct_for(fmt, 1)
            end = self.pos + s.size
            if end > len(self.data):
                self.fail(f'truncated data (need {s.size} bytes)')
            raw = self.data[self.pos:end]
            value = s.unpack_from(raw, 0)[0]
            if fmt == 'f' and not math.isfinite(value):
                value = repr(value)
            self.segments.append(dict(path=name, offset=self.pos, type=fmt,
                                      count=1, value=value, raw=raw.hex()))
            self.pos = end
            return value
        s = _struct_for(fmt, count)
        raw = self.take(s.size)
        values = list(s.unpack(raw))
        if fmt == 'f':
            # JSON has no NaN/Infinity. Keep special values as labelled strings.
            values = [v if math.isfinite(v) else repr(v) for v in values]
        self.segments.append(dict(path=name, offset=self.pos-len(raw), type=fmt,
                                  count=count, value=values, raw=raw.hex()))
        return values

    def count(self, name, fmt='I'):
        value = self.number(name, fmt)
        if not isinstance(value, int) or value < 0 or value > len(self.data):
            self.fail(f'invalid count {name}={value}')
        return value

    def string(self, name):
        start = self.pos
        n = struct.unpack('<I', self.take(4))[0]
        value = self.take(n*2).decode('utf-16-le', errors='surrogatepass')
        self.segments.append(dict(path=name, offset=start, type='string',
                                  value=value, raw=self.data[start:self.pos].hex()))
        return value

    def flag(self, name):
        # Native readers test the byte against zero (e.g. 0x61F8CE,
        # 0x6A3CE6), not against canonical 1. Retain noncanonical true bytes.
        return self.number(name, 'B')

    def optional(self, name, callback):
        if self.flag(name+'.present'):
            return callback(name)

    def field(self, name, callback):
        if not self.tagged:
            return callback(name)
        token = self.number(name+'.field_token', 'H')
        index = self.number(name+'.field_id', 'h')
        if token == 0x27BB:
            if index not in self.fields:
                self.fail(f'undefined field reference {index}')
            return self.fields[index]
        if token != 0x27AA or index in self.fields:
            self.fail('invalid/duplicate field definition')
        result = callback(name)
        self.fields[index] = result
        return result

    def xml(self, name):
        self.depth += 1
        if self.depth > 128:
            self.fail('XML nesting limit')
        self.string(name+'.tag')
        self.string(name+'.text')
        for i in range(self.count(name+'.attributes')):
            self.string(f'{name}.attribute[{i}].key')
            self.string(f'{name}.attribute[{i}].value')
        for i in range(self.count(name+'.children')):
            self.xml(f'{name}.child[{i}]')
        self.depth -= 1

    def object(self, name='root'):
        start = self.pos
        self.depth += 1
        if self.depth > 128:
            self.fail('object nesting limit')
        if self.tagged:
            token = self.number(name+'.object_token', 'H')
            if token == 0x47BB:
                index = self.number(name+'.reference', 'h')
                if index not in self.objects:
                    self.fail(f'undefined object reference {index}')
                self.depth -= 1
                return self.objects[index]
            if token != 0x47AA:
                self.fail(f'invalid object token {token:X}')
        stamp = self.number(name+'.class_stamp')
        cls = CLASSES.get(stamp)
        if cls is None:
            import native_registry
            labels = native_registry.names(stamp)
            known = ' ('+', '.join(labels)+')' if labels else ''
            self.fail(f'unsupported class stamp 0x{stamp:08X}{known} at {name}')
        if self.layout == 'legacy-v1' and cls in NATIVE_EXTENSION_CLASSES:
            self.fail(f'no verified legacy-v1 layout for {cls}')
        index = self.number(name+'.object_id', 'h') if self.tagged else len(self.nodes)
        if index in self.objects:
            self.fail(f'duplicate object id {index}')
        node = dict(path=name, cls=cls, id=index, offset=start)
        self.objects[index] = node
        self.nodes.append(node)
        if cls in ('KartSequence','CharSequence'):
            self.number(name+'.timing','I',3)
            if cls == 'KartSequence':
                i = 0
                while self.pos < len(self.data):
                    self.object(f'{name}.controllers[{i}]')
                    i += 1
            else:
                for i in range(25):
                    self.object(f'{name}.controllers[{i}]')
                n = self.count(name+'.events.count')
                self.number(name+'.events','I',n)
        elif cls.startswith('Re'):
            node['name'] = self.string(name+'.name')
            n = self.count(name+'.child_count')
            for i in range(n):
                self.object(f'{name}.children[{i}]')
            for key, count in [('rotation',9), ('position',3), ('scale',3), ('bounds',6)]:
                self.number(name+'.'+key, 'f', count)
            self.number(name+'.unknown70','B')
            self.number(name+'.unknown74','f')
            self.number(name+'.unknown78','f',6)
            self.number(name+'.unknown90','f')
            self.number(name+'.unknown94','B')
            if self.layout == 'legacy-v1':
                # Older tagged files carry an additional, as yet unnamed word.
                # Preserve it without assigning a speculative semantic meaning.
                self.number(name+'.legacy_reserved')
            properties = ['visibility','prs','controller','alpha','backface','fog','material','texture','toon','wire','zbuffer']
            if self.layout == 'legacy-v1':
                properties.remove('wire')
            for key in properties:
                self.optional(name+'.'+key, self.object)
            self.optional(name+'.additional', lambda n: self.field(n,self.xml))
            if cls == 'ReKart':
                self.number(name+'.kart_flags')
                self.number(name+'.kart_vectors','f',10)
            elif cls in ('ReTriList','ReTriStrip'):
                self.number(name+'.mesh_flags')
                node['mesh'] = self.field(name+'.mesh', self.vertices)
            elif cls in ('ReToonRigid','ReBalloon'):
                self.number(name+'.mesh_flags')
                node['mesh'] = self.field(name+'.mesh',self.toon_mesh)
            elif cls == 'ReCharacter':
                self.number(name+'.character_flags')
            elif cls == 'ReToonSkinned':
                self.number(name+'.mesh_flags')
                node['mesh'] = self.field(name+'.skin',self.skin_mesh)
                self.optional(name+'.skin_controller',self.object)
            elif cls == 'ReBillboard':
                self.number(name+'.billboard_flags')
            elif cls == 'ReSandEffect':
                self.number(name+'.render_flags')
            elif cls == 'ReParticleEmitter':
                self.number(name+'.render_flags')
                self.optional(name+'.particle_controller',self.object)
            elif cls == 'ReCamera':
                self.number(name+'.camera_flags','B')
                for i in range(3):
                    self.number(f'{name}.camera[{i}]','f')
                    self.optional(f'{name}.camera_controller[{i}]',self.object)
        elif cls == 'AlphaProperty':
            fields = [('blend','B'),('source','I'),('destination','I'),('test','B'),('function','I'),('reference','B')]
            if self.layout == 'legacy-v1':
                fields = [(key,fmt) for key,fmt in fields if key not in ('blend','test')]
            for key, fmt in fields:
                self.number(name+'.'+key,fmt)
        elif cls == 'BackFaceProperty':
            self.number(name+'.cull')
        elif cls == 'WireProperty':
            self.number(name+'.enabled','B')
        elif cls == 'ToonProperty':
            self.number(name+'.enabled','B')
            self.number(name+'.outline','B')
            self.number(name+'.modes','I',2)
            self.number(name+'.color1','f',3)
            self.number(name+'.mode2','I')
            self.number(name+'.color2','f',3)
        elif cls == 'FogProperty':
            self.number(name+'.modes','I',2)
            self.number(name+'.parameters','f',4)
        elif cls == 'ZBufProperty':
            self.number(name+'.function')
            self.number(name+'.write','B')
        elif cls == 'MtlProperty':
            self.number(name+'.colors','I',4)
            self.number(name+'.power','f')
            self.number(name+'.flag','B')
            self.number(name+'.unknown')
            for i in range(4):
                self.optional(f'{name}.controller[{i}]',self.object)
        elif cls == 'TexProperty':
            self.number(name+'.operation')
            self.optional(name+'.texture_path',lambda n:self.field(n,self.string))
            self.number(name+'.sampler','I',6)
            for i in range(5):
                self.optional(f'{name}.uv_controller[{i}]',self.object)
            self.number(name+'.alpha','f')
            self.optional(name+'.alpha_controller',self.object)
            self.optional(name+'.additional',lambda n:self.field(n,self.xml))
        elif cls.endswith('Tontroller'):
            self.number(name+'.timing','i',6 if self.layout == 'legacy-v1' else 8)
            if cls == 'PathTontroller':
                # 0x6A1F40 -> 0x6A2080 -> ReadField -> vector keyframes;
                # 0x69FDD0 -> 0x69FE70 -> ReadField -> scalar keyframes.
                # These are AA27/BB27 fields, not AA47/BB47 objects.
                self.optional(name+'.path_vector',lambda n:self.field(n,lambda m:self.keyframes(m,'position')))
                self.optional(name+'.path_scalar',lambda n:self.field(n,lambda m:self.keyframes(m,'float')))
                for key,fmt,count in PATH_TAIL_LAYOUT:
                    self.number(name+'.'+key,fmt,count)
            elif cls == 'ParticleTontroller':
                # Native 0x6A72B0 field read order. Neutral names/word values:
                # disk widths are established; numeric semantics are not.
                for key,fmt,count in PARTICLE_LAYOUT:
                    self.number(name+'.'+key,fmt,count)
            elif cls == 'MorphTontroller':
                self.field(name+'.frames',self.morph_frames)
            elif cls == 'PRSTontroller':
                for kind in ('position','rotation','scale'):
                    self.optional(name+'.'+kind,lambda n,k=kind:self.field(n,lambda m:self.keyframes(m,k)))
                if self.layout != 'legacy-v1':
                    self.number(name+'.options','I',6)
            elif cls != 'Tontroller':
                kind = dict(FloatTontroller='float',IntTontroller='int',ColorTontroller='color',VisTontroller='visibility')[cls]
                self.field(name+'.keys',lambda n:self.keyframes(n,kind))
        elif cls == 'TontrollerGroup':
            self.string(name+'.name')
        elif cls in EMPTY_NATIVE_CLASSES:
            # These vtable decoders resolve directly to Object::Decode, whose
            # native body 0x687CD0 consumes no bytes. Runtime state is not implied.
            pass
        elif cls.startswith('To') or cls == 'TrackObject':
            self.string(name+'.name')
            self.optional(name+'.additional',lambda n:self.field(n,self.xml))
            if cls == 'ToRoad':
                self.number(name+'.road_flag','B')
                self.road(name+'.sectors')
            elif cls == 'ToBlackPlane':
                self.number(name+'.points_and_normal','f',15)
                self.number(name+'.flags','B',4)
            elif cls == 'ToMinimap':
                self.number(name+'.parameters','I',6)
            elif cls in ('ToDummy','ToItemCube','ToLucci','ToMovableObject'):
                self.number(name+'.transform','f',15)
                if cls == 'ToMovableObject':
                    self.object(name+'.controller')
                if cls != 'ToDummy':
                    self.number(name+'.flags')
            elif cls in ('ToMesh','ToEventMesh'):
                n = self.count(name+'.indices.count','H')
                indexes = self.number(name+'.indices','H',n)
                pc = self.count(name+'.positions.count','H')
                self.number(name+'.positions','f',pc*3)
                if any(v >= pc for v in (indexes if isinstance(indexes,list) else [indexes])):
                    self.fail('track mesh index outside position array')
                if cls == 'ToEventMesh':
                    self.string(name+'.event')
        elif cls == 'TableItem':
            for i in range(self.count(name+'.row_count')):
                prefix = f'{name}.rows[{i}]'
                self.number(prefix+'.id','H',2)
                for key in ('name','description','image'):
                    self.string(prefix+'.'+key)
                self.number(prefix+'.flag','B')
        elif cls == 'TableStockItem':
            for i in range(self.count(name+'.row_count')):
                prefix = f'{name}.rows[{i}]'
                self.number(prefix+'.stock_id')
                self.number(prefix+'.items','H',4)
        elif cls == 'TableStock':
            for i in range(self.count(name+'.row_count')):
                prefix = f'{name}.rows[{i}]'
                self.number(prefix+'.id')
                self.string(prefix+'.name')
                self.number(prefix+'.card_id')
                self.number(prefix+'.flag','B')
                self.number(prefix+'.values','I',2)
                self.number(prefix+'.flags','B',4)
                self.number(prefix+'.value')
                self.number(prefix+'.type','H')
        elif cls == 'TableStockCard':
            for i in range(self.count(name+'.row_count')):
                prefix = f'{name}.rows[{i}]'
                self.number(prefix+'.id')
                self.string(prefix+'.name')
                self.number(prefix+'.type','H')
                self.string(prefix+'.description')
                self.string(prefix+'.image')
                self.number(prefix+'.category','H')
                self.number(prefix+'.flag1','B')
                self.number(prefix+'.flag2','B')
                self.number(prefix+'.value')
        elif cls == 'TrackContainer':
            self.string(name+'.name')
            self.object(name+'.scene')
            for i in range(self.count(name+'.events')):
                self.object(f'{name}.event[{i}]')
        else:
            self.fail('registered class has no implemented decoder: '+cls)
        node['end'] = self.pos
        self.depth -= 1
        return node

    def vertices(self, name):
        n = self.count(name+'.vertex_count','H')
        start = len(self.segments)
        for key, width, fmt in [('positions',3,'f'),('normals',3,'f'),('colors',1,'I')]:
            if self.flag(name+'.'+key+'.present'):
                self.number(name+'.'+key,fmt,n*width)
        uv = self.count(name+'.uv_channels','H')
        self.number(name+'.uv','f',n*uv*2)
        implicit = self.flag(name+'.index_flags')
        if implicit:
            self.object(name+'.morph')
        count = self.count(name+'.index_count','H')
        indexes = self.number(name+'.indices','H',count)
        if any(v >= n for v in (indexes if isinstance(indexes,list) else [indexes])):
            self.fail('mesh index outside vertex array')
        return dict(kind='triangles',vertices=n,indices=count,segment=start)

    def toon_mesh(self, name):
        start = len(self.segments)
        counts = []
        for key in ('positions','normals','uv'):
            n = self.count(name+'.'+key+'.count')
            counts.append(n)
            self.number(name+'.'+key,'f',n*3)
        n = self.count(name+'.face_count')
        faces = self.number(name+'.faces','H',n*10)
        if n:
            pos_count, _, uv_count = counts
            for i in range(n):
                base = i*10
                if any(v >= uv_count for v in faces[base:base+3]):
                    self.fail('toon face UV index outside UV array')
                if any(v != 0xFFFF and v >= n for v in faces[base+3:base+6]):
                    self.fail('toon adjacent face index outside face array')
                if any(v >= pos_count for v in faces[base+6:base+9]):
                    self.fail('toon face position index outside position array')
        return dict(kind='toon',vertices=counts[0],faces=n,segment=start)

    def skin_mesh(self, name):
        result = dict(kind='skin')
        arrays = {}
        for key, width in [('vertices',36),('uv',12),('faces',20),('bones',100)]:
            count = self.count(name+'.'+key+'.count')
            if count*width > len(self.data)-self.pos:
                self.fail(f'truncated skin {key} array')
            records = []
            for i in range(count):
                prefix = f'{name}.{key}[{i}]'
                if key == 'vertices':
                    self.number(prefix+'.position','f',3)
                    self.number(prefix+'.normal','f',3)
                    indices = self.number(prefix+'.bone_indices','H',2)
                    weights = self.number(prefix+'.weights','f',2)
                    records.append((indices,weights))
                elif key == 'uv':
                    vertex = self.number(prefix+'.vertex_index','I')
                    self.number(prefix+'.coordinates','f',2)
                    records.append(vertex)
                elif key == 'faces':
                    uv = self.number(prefix+'.uv_indices','H',3)
                    adjacent = self.number(prefix+'.adjacent_faces','H',3)
                    positions = self.number(prefix+'.position_indices','H',3)
                    self.number(prefix+'.flag0','B')
                    self.number(prefix+'.flag1','B')
                    records.append((uv,adjacent,positions))
                else:
                    # Two native 48-byte affine records; their exact bind/local
                    # conventions remain under investigation.
                    self.number(prefix+'.transform0','f',12)
                    self.number(prefix+'.transform1','f',12)
                    parent = self.number(prefix+'.parent_index','H')
                    hierarchy = self.number(prefix+'.hierarchy_flag','B')
                    self.number(prefix+'.deform_flag','B')
                    records.append((parent,hierarchy))
            arrays[key] = records
            result[key] = count
        for indices,weights in arrays['vertices']:
            # The native bounds path always uses the first bone and only uses
            # the second when its weight is nonzero. Do not reject inactive 255.
            if indices[0] >= result['bones'] or (weights[1] != 0 and indices[1] >= result['bones']):
                self.fail('active skin bone index outside bone array')
        if any(v >= result['vertices'] for v in arrays['uv']):
            self.fail('skin UV vertex index outside vertex array')
        for uv,adjacent,positions in arrays['faces']:
            if any(v >= result['uv'] for v in uv):
                self.fail('skin face UV index outside UV array')
            if any(v >= result['vertices'] for v in positions):
                self.fail('skin face position index outside vertex array')
            if any(v != 0xFFFF and v >= result['faces'] for v in adjacent):
                self.fail('skin adjacent face index outside face array')
        # Native hierarchy processing starts at bone 1. Root parent 255 is not
        # dereferenced; parents of enabled descendants must already exist.
        for i,(parent,hierarchy) in enumerate(arrays['bones']):
            if i and hierarchy and parent >= i:
                self.fail('skin hierarchy parent must precede child')
        return result

    def road(self, name):
        for i in range(self.count(name+'.count')):
            prefix = f'{name}[{i}]'
            self.string(prefix+'.name')
            pts = self.count(prefix+'.points.count')
            self.number(prefix+'.points','f',pts*3)
            n = self.count(prefix+'.triangles.count')
            triangles = self.number(prefix+'.triangles','H',n*3)
            if any(v >= pts for v in (triangles if isinstance(triangles,list) else [triangles])):
                self.fail('road triangle index outside points array')
            self.string(prefix+'.material')
            n = self.count(prefix+'.indices.count')
            indices = self.number(prefix+'.indices','H',n*3)
            if any(v >= pts for v in (indices if isinstance(indices,list) else [indices])):
                self.fail('road index outside points array')
            n = self.count(prefix+'.events.count')
            self.number(prefix+'.events','f',n*9)

    def morph_frames(self, name):
        for i in range(self.count(name+'.frame_count')):
            prefix = f'{name}.frame[{i}]'
            n = self.count(prefix+'.vertex_count','H')
            for key, width, fmt in [('positions',3,'f'),('normals',3,'f'),('colors',1,'I'),('uv',2,'f')]:
                if self.flag(prefix+'.'+key+'.present'):
                    self.number(prefix+'.'+key,fmt,n*width)
            self.field(prefix+'.weights',lambda n:self.keyframes(n,'float'))

    def keyframes(self, name, kind):
        start = self.pos
        mode = self.number(name+'.interpolation')
        # Special axis modes do not repeat disk data by this allocation count.
        # Bound ordinary arrays by their actual byte stride below, rather than
        # incorrectly requiring allocation metadata <= stream byte length.
        n = self.number(name+'.count')
        self.keyframe_streams.append(dict(path=name,kind=kind,mode=mode,count=n,offset=start))
        if kind in ('position','scale') and mode == 5:
            # Native 0x6ACCD0 reads one base key, then exactly three scalar
            # channels. The outer count is allocation metadata, not axis count.
            self.number(name+'.base_time','I')
            self.number(name+'.base_value','f',3)
            for axis in range(3):
                self.keyframes(name+'.axis'+str(axis),'float')
            return
        if kind == 'rotation' and mode == 4:
            self.number(name+'.base_time','i')
            self.number(name+'.base_value','f',4)
            for axis in 'xyz':
                self.keyframes(name+'.'+axis,'float')
            return
        layout = KEYFRAME_LAYOUTS[kind].get(mode)
        if layout is None:
            self.fail(f'unsupported {kind} interpolation {mode}')
        width = sum(struct.calcsize('<'+fmt)*count for _,fmt,count in layout)
        if n*width > len(self.data)-self.pos:
            self.fail(f'truncated {kind} keyframe array (need {n*width} bytes)')
        for i in range(n):
            prefix = f'{name}.keys[{i}]'
            for field,fmt,count in layout:
                self.number(prefix+'.'+field,fmt,count)

    def parse(self):
        root = self.object()
        if root['cls'].startswith('Table'):
            while self.pos < len(self.data):
                self.object('tables['+str(len(self.nodes))+']')
        if self.pos != len(self.data):
            self.fail(f'{len(self.data)-self.pos} trailing bytes')
        return dict(format='Slop1s-scene-2',layout=self.layout,tagged=self.tagged,size=len(self.data),
                    sha256=hashlib.sha256(self.data).hexdigest(),nodes=self.nodes,
                    keyframe_streams=self.keyframe_streams,segments=self.segments)


def crypt(data, key):
    extended = b''.join(struct.pack('<I', ((key ^ 0x8473FBC1)-i*0x7B8C043F)&0xFFFFFFFF) for i in range(16))
    return bytes(v ^ extended[i % 64] for i,v in enumerate(data))


def unwrap(data):
    if len(data) < 10 or data[4] != 0x53:
        return data, None
    size, magic, mode, checksum = struct.unpack_from('<IBBI', data)
    # Require size and mode to match KR envelope framing before treating the
    # stream as wrapped: tagged TrackObject (0x1953044C) and untagged streams
    # whose first body byte is 0x53 legitimately have data[4] == 0x53.
    if size != len(data) - 4 or mode not in (0, 1, 2, 3):
        return data, None
    offset = 10
    key = 0
    if mode & 2:
        if offset + 4 > len(data):
            raise FormatError('Truncated KR envelope')
        key = struct.unpack_from('<I', data, offset)[0]
        offset += 4
    length = None
    if mode & 1:
        if offset + 4 > len(data):
            raise FormatError('Truncated KR envelope')
        length = struct.unpack_from('<I', data, offset)[0]
        offset += 4
        if length > 512*1024*1024:
            raise FormatError('KR uncompressed size exceeds limit')
    payload = data[offset:]
    if mode & 2:
        payload = crypt(payload, key)
    if mode & 1:
        decoder = zlib.decompressobj()
        try:
            payload = decoder.decompress(payload, length + 1)
        except zlib.error as error:
            raise FormatError(f'KR zlib decompression failed: {error}') from error
        if len(payload) != length or not decoder.eof or decoder.unused_data:
            raise FormatError('KR decompressed size/stream mismatch')
    if zlib.adler32(payload, 0) != checksum:
        raise FormatError('KR payload checksum mismatch')
    return payload, dict(mode=mode, key=key, original=data.hex())


def parse(data, layout='auto'):
    plain, envelope = unwrap(data)
    failures = []
    for candidate in (('modern','legacy-v1') if layout == 'auto' else (layout,)):
        try:
            result = Parser(plain,candidate).parse()
            break
        except (FormatError, struct.error, UnicodeError) as error:
            failures.append(candidate+': '+str(error))
    else:
        raise FormatError('; '.join(failures))
    if envelope:
        result['envelope'] = envelope
    return result


def _same_scalar(kind, orig, value):
    if isinstance(value, bool):
        return False
    if orig != value:
        return False
    if kind == 'f' and isinstance(orig, float) and orig == 0.0:
        return math.copysign(1.0, orig) == math.copysign(1.0, float(value))
    return True


def encode(document):
    if not isinstance(document, dict) or document.get('format') != 'Slop1s-scene-2':
        raise FormatError('Unsupported scene document')
    segments = document.get('segments')
    if not isinstance(segments, list):
        raise FormatError('Scene document missing segments list')
    chunks = []
    append = chunks.append
    fromhex = bytes.fromhex
    isfinite = math.isfinite
    for segment in segments:
        if not isinstance(segment, dict):
            raise FormatError('Invalid segment entry')
        raw = fromhex(segment['raw'])
        kind = segment['type']
        if kind == 'bytes':
            append(raw)
            continue
        value = segment['value']
        if kind == 'string':
            if not isinstance(value, str):
                raise FormatError('String value expected at ' + str(segment.get('path', '')))
            encoded = value.encode('utf-16-le',errors='surrogatepass')
            append(_STRUCT_1['I'].pack(len(encoded)//2))
            append(encoded)
            continue
        if kind not in _STRUCT_1:
            raise FormatError('Unsupported segment type: ' + str(kind))
        count = segment['count']
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise FormatError('Invalid segment count at ' + str(segment.get('path', '')))
        if count == 1:
            if isinstance(value, bool):
                raise FormatError('Boolean value not allowed for numeric field at ' + str(segment.get('path', '')))
            s = _STRUCT_1[kind]
            orig = s.unpack(raw)[0]
            if kind == 'f' and not isfinite(orig):
                orig = repr(orig)
            if _same_scalar(kind, orig, value):
                append(raw)
            else:
                append(s.pack(value))
            continue
        if not isinstance(value, list):
            raise FormatError('Array value expected at ' + str(segment.get('path', '')))
        if any(isinstance(v, bool) for v in value):
            raise FormatError('Boolean value not allowed for numeric array at ' + str(segment.get('path', '')))
        s = _struct_for(kind, count)
        original = list(s.unpack(raw))
        if kind == 'f':
            original = [v if isfinite(v) else repr(v) for v in original]
        if len(value) != count:
            raise FormatError('Array count changed at '+segment['path'])
        if all(_same_scalar(kind, o, v) for o, v in zip(original, value)):
            append(raw)
        else:
            append(s.pack(*value))
    data = b''.join(chunks)
    # Reparse edited streams: counts, references and boundaries must remain valid.
    Parser(data,document.get('layout','modern')).parse()
    envelope = document.get('envelope')
    if envelope:
        original = bytes.fromhex(envelope['original'])
        if unwrap(original)[0] == data:
            return original
        mode, key = envelope['mode'], envelope['key']
        if mode not in (0,1,2,3):
            raise FormatError('Invalid KR envelope mode')
        body = struct.pack('<BBI',0x53,mode,zlib.adler32(data,0))
        if mode & 2:
            body += struct.pack('<I',key)
        if mode & 1:
            body += struct.pack('<I',len(data))
        payload = zlib.compress(data,9) if mode & 1 else data
        if mode & 2:
            payload = crypt(payload,key)
        body += payload
        return struct.pack('<I',len(body))+body
    return data
