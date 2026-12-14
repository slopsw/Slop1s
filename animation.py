"""Scalar segment evaluation from the preserved client; not a playback engine.

Profile: IEEE binary64 intermediate arithmetic, binary32 input/output and the
native cubic B spill. Equivalent x87 control word: 0x027F (53-bit precision).
No controller clocks, quaternion or vector evaluation here.
"""
import math
import struct


def f32(value):
    value=float(value)
    if not math.isfinite(value):
        raise ValueError('Scalar preview requires finite values')
    try:
        result=struct.unpack('<f',struct.pack('<f',value))[0]
    except OverflowError as error:
        raise ValueError('Scalar preview overflows binary32') from error
    if not math.isfinite(result):
        raise ValueError('Scalar preview overflows binary32')
    return result


def prepare_scalar_tcb(keys):
    """Derive mode-2 incoming/outgoing tangents, including native f32 spills.

    coefficients are stored in tension, continuity, bias order. Runtime keys
    are 32 bytes, with derived incoming/outgoing at +24/+28; disk keys are 20.
    Caller validates strictly ascending unsigned times before curve evaluation.
    """
    prepared=[dict(k) for k in keys]
    if len(keys)<2:return prepared
    for i,key in enumerate(keys):
        value=f32(key['value'])
        tension,continuity,bias=[f32(x) for x in key['coefficients']]
        if i==0:
            previous=f32(2.0*value-f32(keys[1]['value']))
            following=f32(keys[1]['value']);dt0=dt1=1
        elif i==len(keys)-1:
            previous=f32(keys[i-1]['value'])
            following=f32(2.0*value-previous);dt0=dt1=1
        else:
            previous=f32(keys[i-1]['value']);following=f32(keys[i+1]['value'])
            dt0=(key['time']-keys[i-1]['time'])&0xFFFFFFFF
            dt1=(keys[i+1]['time']-key['time'])&0xFFFFFFFF
        d0=f32(value-previous);d1=f32(following-value)
        cp=f32(1.0+continuity);cm=f32(1.0-continuity)
        bp=f32(1.0+bias);bm=f32(1.0-bias)
        half=(1.0-tension)*0.5
        p=f32(half*cp)
        # Native fst without pop: q's live precision is used only in incoming.
        q=f32(half)*cm
        incoming=f32(q*bp*d0+p*bm*d1)
        outgoing=f32(p*bp*d0+f32(q)*bm*d1)
        total=(dt0+dt1)&0xFFFFFFFF
        if not total:raise ValueError('TCB duration sum wraps to zero')
        factor=f32(2.0/total)
        prepared[i].update(left=f32(dt0*factor*incoming),right=f32(dt1*factor*outgoing))
    return prepared


def scalar_segment(mode, u, left, right):
    """Evaluate a normalized segment, with native left/right tangent order.

    Keys are mappings with value and (for mode 0) left/right slopes. Tangents are
used directly: the native segment routine does not multiply by key duration.
    u may extrapolate. Use prepare_scalar_tcb before evaluating mode-2 segments.
"""
    if type(mode) is not int or mode not in (0,1,3):
        raise ValueError('Segment evaluation requires modes 0/1/3; preprocess mode 2 first')
    u=f32(u);v0=f32(left['value']);v1=f32(right['value'])
    if mode==3:
        return v0
    if mode==1:
        return f32((1.0-u)*v0+u*v1)
    r0=f32(left['right']);l1=f32(right['left'])
    delta=v1-v0
    b=f32(3.0*delta-(2.0*r0+l1))
    # Native fst (without pop) leaves A in the x87 register: do not f32(A).
    a=(r0+l1)-2.0*delta
    return f32(((a*u+b)*u+r0)*u+v0)


def _validate_key_times(keys):
    if not keys:
        raise ValueError('Cannot sample an empty scalar stream')
    times=[]
    for key in keys:
        time=key['time']
        if type(time) is not int or not -0x80000000<=time<=0xFFFFFFFF:
            raise ValueError('Key time is outside the 32-bit storage range')
        times.append(time&0xFFFFFFFF)
    if any(a>=b for a,b in zip(times,times[1:])):
        raise ValueError('Scalar preview requires strictly increasing unsigned key times')
    return times


def scalar_curve(mode, keys, tick, cursor=0):
    """Return (value, cursor) for raw unsigned key time, retaining native state.

    Strictly increasing unsigned times are required for deterministic preview.
    Native malformed/duplicate-time behavior is not normalized or repaired.
    Exact next-key timestamps select the preceding segment unless the saved
    cursor is already at that key. Before-first uses unsigned subtraction and
    extrapolation; after-last returns the last value. Cursor starts at zero.
    """
    if type(mode) is not int or mode not in (0,1,2,3):
        raise ValueError('Scalar preview supports modes 0, 1, 2 and 3 only')
    if type(tick) is not int or not 0<=tick<=0xFFFFFFFF:
        raise ValueError('Raw key time must be a u32 integer')
    times=_validate_key_times(keys)
    if type(cursor) is not int or not 0<=cursor<len(keys):
        raise ValueError('Scalar preview cursor is outside the key array')
    if mode==2:
        keys=prepare_scalar_tcb(keys);mode=0
    if len(keys)==1:return f32(keys[0]['value']),cursor
    index=0 if tick<times[cursor] else cursor
    while index+1<len(keys) and tick>times[index+1]:index+=1
    if index+1==len(keys):return f32(keys[-1]['value']),index
    u=f32(((tick-times[index])&0xFFFFFFFF)/((times[index+1]-times[index])&0xFFFFFFFF))
    return scalar_segment(mode,u,keys[index],keys[index+1]),index


def sample_document(document, path, ticks):
    """Sample an explicit scalar definition or its shared-field alias.

    Call with freshly parsed metadata; edited workspaces must be serialized and
    reparsed first. Each request resets the cursor; ticks share it in given order.
    """
    if not isinstance(path,str) or not path:
        raise ValueError('Specify a keyframe stream path')
    if not 1<=len(ticks)<=1000:
        raise ValueError('Provide 1..1000 raw key times')
    fields={s['path']:s.get('value') for s in document['segments']}
    definitions={s['path']:s for s in document['keyframe_streams']}
    definition=path
    if definition not in definitions and fields.get(path+'.field_token')==0x27BB:
        index=fields[path+'.field_id']
        candidates=[name for name in definitions if fields.get(name+'.field_token')==0x27AA
                    and fields.get(name+'.field_id')==index]
        if len(candidates)==1:definition=candidates[0]
    stream=definitions.get(definition)
    if stream is None:raise ValueError('No keyframe definition found at path: '+path)
    if stream['kind']!='float' or stream['mode'] not in (0,1,2,3):
        raise ValueError('Preview supports scalar float definitions in modes 0, 1, 2 and 3 only')
    keys=[]
    for i in range(stream['count']):
        prefix=f'{definition}.keys[{i}]'
        key=dict(time=fields[prefix+'.time'],value=fields[prefix+'.value'])
        if stream['mode']==0:
            key.update(left=fields[prefix+'.left_slope'],right=fields[prefix+'.right_slope'])
        elif stream['mode']==2:key['coefficients']=fields[prefix+'.coefficients']
        keys.append(key)
    evaluation_mode=stream['mode']
    if evaluation_mode==2:
        _validate_key_times(keys)
        keys=prepare_scalar_tcb(keys);evaluation_mode=0
    values=[];cursor=0
    for tick in ticks:
        value,cursor=scalar_curve(evaluation_mode,keys,tick,cursor)
        values.append(dict(time=tick,value=value,float32_le=struct.pack('<f',value).hex(),cursor=cursor))
    return dict(requested_path=path,definition_path=definition,kind='float',mode=stream['mode'],
                key_count=len(keys),time_domain='raw-u32-key-ticks',controller_clock_applied=False,
                cursor_policy='starts at zero; retained across times in request order',samples=values,
                numeric_profile='binary32 inputs/output, binary64 intermediate arithmetic; x87 CW 0x027F',
                evidence_scope='preserved-client scalar math and key selection; not complete game playback')
