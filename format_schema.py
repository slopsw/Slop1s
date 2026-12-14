"""Machine-readable disk-layout descriptions; incomplete sections stay explicit."""
import struct
import scene

NATIVE_MODES = {'float':(0,1,2,3),'position':(0,1,2,3,5),
                'scale':(0,1,2,3,5),'rotation':(0,1,2,3,4),
                'color':(0,1,2,3),'visibility':(3,),'int':(3,)}
NATIVE_TYPES = {'float':0,'position':1,'scale':1,'rotation':2,
                'color':3,'visibility':4,'int':5}
TYPES = {'i':'i32','I':'u32','f':'f32','B':'u8','H':'u16'}


def fields(layout):
    result=[];offset=0
    for name,fmt,count in layout:
        size=struct.calcsize('<'+fmt)*count
        result.append(dict(name=name,type=TYPES[fmt],count=count,offset=offset,bytes=size))
        offset+=size
    return dict(bytes=offset,fields=result)


def schema():
    kinds={}
    for kind,modes in scene.KEYFRAME_LAYOUTS.items():
        records={}
        for mode,layout in sorted(modes.items()):
            record=fields(layout)
            record['evidence']='native-reader' if mode in NATIVE_MODES[kind] else 'retained-unverified-compatibility-assumption'
            records[str(mode)]=record
        special={}
        if kind in ('position','scale'):
            special['5']=dict(base=fields((('base_time','I',1),('base_value','f',3))),
                channels=['axis0','axis1','axis2'],channel_type='float',
                outer_count_role='allocation metadata; not number of channels')
        if kind=='rotation':
            special['4']=dict(base=fields((('base_time','i',1),('base_value','f',4))),
                channels=['x','y','z'],channel_type='float',
                outer_count_role='not number of channels')
        kinds[kind]=dict(native_type=NATIVE_TYPES[kind],native_modes=list(NATIVE_MODES[kind]),
                         records=records,special_modes=special)
    extensions={name:dict(base='Object',body_bytes=0,native_decoder='0x00687CD0',
                         semantics='native decoder consumes no body; runtime members are not implied')
                for name in sorted(scene.EMPTY_NATIVE_CLASSES)}
    extensions.update({
        'ReHeadBand':dict(base='Relement',extra_bytes=0,native_decoder='0x0061F7A0'),
        'ReSandEffect':dict(base='Relement',extra=fields((('render_flags','I',1),)),native_decoder='0x00642710'),
        'ReBalloon':dict(base='ReToonRigid',extra_bytes=0,native_decoder='0x006BB490'),
        'ReParticleEmitter':dict(base='Relement',extra=fields((('render_flags','I',1),)),
            optional_objects=['particle_controller'],native_decoder='0x006BA5D0'),
        'PathTontroller':dict(base='Tontroller',optional_fields=[dict(name='path_vector',type='shared-keyframes',kind='position'),dict(name='path_scalar',type='shared-keyframes',kind='float')],
            fixed_tail=fields(scene.PATH_TAIL_LAYOUT),native_decoder='0x006A3CB0'),
        'ParticleTontroller':dict(base='Tontroller',fixed_tail=fields(scene.PARTICLE_LAYOUT),
            native_decoder='0x006A72B0',semantics='neutral raw words; parameter names refer to native object offsets, not disk offsets'),
        'TontrollerGroup':dict(base='NamedObject',fields=[dict(name='name',type='utf16le-length-prefixed')],native_decoder='0x00506FB0')})
    for record in extensions.values():
        record['parser_layouts']=['modern']
        record['evidence']='native decoder and synthetic fixtures; actual resource samples missing'
    return dict(format='Slop1s-format-schema-1',schema_version='1.0',complete=False,
        scope='Keyframe streams and native extension class bodies; base scene/object layouts not yet fully machine-specified',
        byte_order='little',header=fields((('interpolation','I',1),('count','I',1))),
        header_scope='keyframe stream header only; not an object or extension-class header',
        records_follow_header=True,kinds=kinds,native_extension_classes=extensions,
        scalar_evaluation=dict(modes=[0,1,2,3],command='sample',time_domain='raw-u32-key-ticks',
            mode2=dict(coefficient_order=['tension','continuity','bias'],
                       preprocessing=['0x6A9C10','0x6A9D40'],runtime_stride=32,disk_stride=20,
                       runtime_tangent_offsets=[24,28],actual_corpus_samples=0,
                       evidence='native preprocessing and evaluation executed on synthetic inputs'),
            controller_clock_applied=False,numeric_profile='binary32 inputs/output, binary64 intermediates; x87 CW 0x027F',
            key_order='strictly increasing unsigned times required for preview; parser retains other sequences',
            cursor='starts at zero, retained in query order; reset only when tick < current key time',
            boundary='advance only while tick > next key time; exact step boundary depends on cursor history',
            evidence='isolated preserved native scalar routines compared bit-for-bit; not complete game playback'),
        optional_object_rule='u8 presence: zero absent, nonzero present; retain original byte',
        class_inventory=dict(command='classes --json',notes='runtime registrations and parser support are distinct; use pagination/prefix'),
        native_evidence=dict(image_sha256='90afad5a6bfe16427386cd5cd473026d46745eeb2e6c8e99e62bb0e26b7e9827',
                             dispatch_table='0x8146B8',dispatch_function='0x6AF510'),
        notes=['Native support describes this preserved client only.',
               'Disk strides exclude runtime object overhead and derived interpolation data.',
               'Times are exposed as i32; native evaluation may compare their bits as unsigned.',
               'Float mode-2 coefficients are tension, continuity, bias; other value types remain separately unverified.',
               'Rotation values contain four floats; quaternion component conventions remain under investigation.',
               'Older opaque workspace tapes remain serializable.'])
