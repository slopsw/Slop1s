"""Versioned, noninteractive CLI contract for automation. GPL-3.0."""
import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import scene

VERSION = '3.0.0'
ERRORS = {2:'USAGE',3:'INPUT_NOT_FOUND',4:'OUTPUT_EXISTS',5:'INVALID_FORMAT',6:'VALIDATION_FAILED',7:'IO_ERROR',8:'PRECONDITION_FAILED'}
STRUCTURAL=('object_token','class_stamp','object_id','reference','field_token','field_id','child_count','count','vertex_count','index_count','uv_channels','interpolation','present','index_flags','attributes','children')


def track_container_paths(document):
    return {n['path'] for n in document.get('nodes',()) if isinstance(n,dict) and n.get('cls')=='TrackContainer'}


def editable(segment, track_containers=()):
    path=segment['path']
    parent, _, leaf = path.rpartition('.')
    if leaf=='events' and parent in track_containers:
        return False
    return segment['type']!='bytes' and leaf not in STRUCTURAL and not path.endswith('_count')


class AgentError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise AgentError(2,message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def schema():
    return dict(protocol='slop-tools',version=VERSION,noninteractive=True,
                flags={'--json':'one JSON envelope on stdout; no prose','--dry-run':'fully validate using temporary storage; do not publish requested output'},
                commands={
                    'schema':dict(arguments=[],writes=False),
                    'format-schema':dict(arguments=[],writes=False,scope='partial machine-readable 1S disk layouts'),
                    'classes':dict(arguments=[],writes=False,options={'--prefix':'class name prefix','--offset':'>=0, default 0','--limit':'1..1000, default 100'},scope='native registration evidence plus parser support; not all entries are 1S asset classes'),
                    'info':dict(arguments=['source.1s'],writes=False,options={'--layout':['auto','modern','legacy-v1']}),
                    'verify':dict(arguments=['source.1s'],writes=False,options={'--layout':['auto','modern','legacy-v1']}),
                    'fields':dict(arguments=['source.1s|workspace'],writes=False,options={'--prefix':'field path prefix','--path':'exact field path','--offset':'>=0, default 0','--limit':'1..1000, default 100','--full':'include unabridged values'}),
                    'sample':dict(arguments=['source.1s|workspace'],writes=False,options={'--path':'required exact scalar keyframe stream or shared-field alias','--time':'required repeatable raw u32 tick; 1..1000 values in evaluation order'},scope='float modes 0/1/2/3, including native TCB preprocessing; raw key time; controller clock not applied; cursor starts at zero'),
                    'extract':dict(arguments=['source.1s','new-workspace'],writes=True,options={'--layout':['auto','modern','legacy-v1']}),
                    'pack':dict(arguments=['workspace','new-output.1s'],writes=True),
                    'patch':dict(arguments=['workspace','patch.json','new-workspace'],writes=True),
                    'audit':dict(arguments=['directory','new-report.json'],writes=True)},
                patch={'schema_version':'1.0','source_sha256':'required hash from fields result','operations':[{'path':'exact segment path','index':'optional zero-based array element','expect':'required current value','value':'replacement'}]},
                exits={str(k):v for k,v in {0:'SUCCESS',**ERRORS}.items()},
                guarantees=['UTF-8 JSON','existing outputs never overwritten','atomic publication in JSON mode','patch requires a source hash and old values','bounded field queries','dry-run never publishes requested output'],
                limits=['file-format validation does not prove game rendering compatibility','patch supports structural scene workspaces, not heuristic raw workspaces','patch forbids structural counters, tokens and binary blobs'])


def load_source(path, validate=True):
    if path.is_dir():
        manifest=json.loads((path/'manifest.json').read_text(encoding='utf-8'))
        if not isinstance(manifest,dict) or manifest.get('format')!='Slop1s-2' or not isinstance(manifest.get('scene'),str):
            raise AgentError(5,'Fields and patch require a Slop1s-2 structural workspace')
        import slop1s
        raw=slop1s.safe(path,manifest['scene']).read_bytes()
        document=json.loads(raw)
        if not isinstance(document,dict) or document.get('format')!='Slop1s-scene-2' or not isinstance(document.get('segments'),list) or not isinstance(document.get('nodes'),list):
            raise AgentError(5,'Unsupported scene document')
        # Validate the entire workspace before exposing it for mutation/sampling.
        if validate:
            scene.encode(document)
        return document,sha(raw),manifest
    raw=path.read_bytes()
    return scene.parse(raw),sha(raw),None


def artifact(path,display):
    if path.is_dir():
        files=[p for p in path.rglob('*') if p.is_file()]
        return dict(path=str(display.resolve()),kind='directory',files=len(files),bytes=sum(p.stat().st_size for p in files))
    data=path.read_bytes()
    return dict(path=str(display.resolve()),kind='file',bytes=len(data),sha256=sha(data))


def write_operation(target,dry_run,callback):
    target=target.resolve()
    if target.exists():
        raise FileExistsError(str(target))
    # Dry-run and uncreated parents stage in system temp so failing writes never create target.parent.
    stage_dir=target.parent if (not dry_run and target.parent.exists()) else None
    with tempfile.TemporaryDirectory(prefix='.slop1s-',dir=stage_dir) as temporary:
        staged=Path(temporary)/target.name
        details=callback(staged) or {}
        result=dict(output=artifact(staged,target),dry_run=dry_run,**details)
        if not dry_run:
            target.parent.mkdir(parents=True,exist_ok=True)
            # Windows rename does not replace an existing file/directory.
            if stage_dir is not None:
                os.rename(staged,target)
            else:
                shutil.move(str(staged),str(target))
        return result


def _strict_equal(a, b):
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def patch(workspace,request_path,output):
    if not workspace.is_dir():
        raise AgentError(2,'Patch input must be a structural workspace directory')
    if not request_path.exists():
        raise FileNotFoundError(str(request_path))
    if not request_path.is_file():
        raise AgentError(2,'Patch request must be a file')
    document,source_hash,manifest=load_source(workspace)
    request=json.loads(request_path.read_text(encoding='utf-8'))
    if not isinstance(request,dict) or request.get('schema_version')!='1.0' or not isinstance(request.get('operations'),list) or not request['operations']:
        raise AgentError(2,'Patch needs schema_version 1.0 and a nonempty operations array')
    if request.get('source_sha256')!=source_hash:
        raise AgentError(8,'Source hash does not match; query fields again before patching')
    changed=copy.deepcopy(document)
    containers=track_container_paths(changed)
    segments={s['path']:s for s in changed['segments']}
    seen=set()
    for operation in request['operations']:
        if not isinstance(operation,dict) or set(operation)-{'path','index','expect','value'} or not {'path','expect','value'}<=set(operation):
            raise AgentError(2,'Patch operations require path, expect and value; index is optional')
        path=operation['path'];index=operation.get('index')
        if index is not None and type(index) is not int:
            raise AgentError(2,'Array index must be an integer')
        if not isinstance(path,str) or path not in segments:
            raise AgentError(8,'Unknown field path: '+str(path))
        if (path,index) in seen:
            raise AgentError(2,'Duplicate field/index operation: '+path)
        seen.add((path,index))
        segment=segments[path]
        if not editable(segment,containers):
            raise AgentError(6,'Structural fields and binary blobs cannot be patched: '+path)
        value=segment['value']
        if index is not None:
            if type(index) is not int or not isinstance(value,list) or not 0<=index<len(value):
                raise AgentError(2,'Array index out of range: '+path)
            current=value[index]
        else:
            current=value
        if not _strict_equal(current, operation['expect']):
            raise AgentError(8,'Expected old value does not match: '+path)
        if index is None:segment['value']=operation['value']
        else:segment['value'][index]=operation['value']
    try:
        encoded=scene.encode(changed)
    except scene.FormatError as error:
        # The source was validated before applying operations. A format failure
        # here describes the proposed edit, not a corrupt input file.
        raise AgentError(6,str(error)) from error
    # Regenerate node names and offsets after variable-length string edits.
    changed=scene.parse(encoded,changed.get('layout','modern'))
    output.mkdir()
    raw=json.dumps(changed,ensure_ascii=True,indent=2,allow_nan=False).encode('utf-8')
    (output/'scene.json').write_bytes(raw)
    new_manifest=dict(manifest,scene='scene.json')
    (output/'manifest.json').write_text(json.dumps(new_manifest,ensure_ascii=True,indent=2),encoding='utf-8')
    return dict(changed_fields=len(seen),source_sha256=source_hash,document_sha256=sha(raw),roundtrip_verified=True)


ALLOWED_OPTIONS = {
    'info': {'layout'},
    'verify': {'layout'},
    'extract': {'layout'},
    'pack': set(),
    'patch': set(),
    'audit': set(),
    'classes': {'prefix', 'offset', 'limit'},
    'fields': {'prefix', 'path', 'offset', 'limit', 'full'},
    'sample': {'path', 'time'},
}


def execute(argv):
    import slop1s
    dry='--dry-run' in argv
    argv=[a for a in argv if a not in ('--json','--dry-run')]
    if not argv or argv[0] in ('schema','--help','-h'):
        if len(argv)>1 or dry:raise AgentError(2,'schema accepts no arguments')
        return 'schema',schema()
    if argv[0]=='--version':
        if len(argv)>1 or dry:raise AgentError(2,'--version accepts no arguments')
        return 'version',dict(version=VERSION)
    if argv[0]=='format-schema':
        if len(argv)>1 or dry:raise AgentError(2,'format-schema accepts no arguments')
        import format_schema
        return 'format-schema',format_schema.schema()
    p=Arguments(add_help=False)
    p.add_argument('command',choices=['info','verify','fields','sample','extract','pack','patch','audit','classes'])
    p.add_argument('paths',nargs='*',type=Path)
    p.add_argument('--layout',choices=['auto','modern','legacy-v1'],default=None)
    p.add_argument('--prefix',default=None)
    p.add_argument('--path',default=None)
    p.add_argument('--time',type=int,action='append',default=None)
    p.add_argument('--offset',type=int,default=None)
    p.add_argument('--limit',type=int,default=None)
    p.add_argument('--full',action='store_true',default=None)
    args=p.parse_intermixed_args(argv)
    command=args.command
    for opt in ('layout','prefix','path','time','offset','limit','full'):
        if getattr(args,opt) is not None and opt not in ALLOWED_OPTIONS[command]:
            raise AgentError(2,f'--{opt} is not supported for {command}')
    layout=args.layout or 'auto'
    prefix=args.prefix or ''
    offset=0 if args.offset is None else args.offset
    limit=100 if args.limit is None else args.limit
    full=bool(args.full)
    times=args.time or []
    expected={'info':1,'verify':1,'fields':1,'sample':1,'extract':2,'pack':2,'patch':3,'audit':2,'classes':0}[command]
    if len(args.paths)!=expected:raise AgentError(2,f'{command} expects {expected} positional paths; use schema --json')
    if offset<0 or not 1<=limit<=1000:raise AgentError(2,'offset must be >=0; limit must be 1..1000')
    if command=='sample':
        if not args.path or not 1<=len(times)<=1000 or any(t<0 or t>0xFFFFFFFF for t in times):
            raise AgentError(2,'sample requires --path and 1..1000 --time values in u32 range')
    if command=='classes':
        if dry:raise AgentError(2,'dry-run applies only to commands that write output')
        import native_registry
        all_entries=native_registry.entries()
        selected=[r for r in all_entries if r['name'].startswith(prefix)]
        page=selected[offset:offset+limit];end=offset+len(page)
        return command,dict(total=len(selected),supported_total=sum(r['supported'] for r in all_entries),
            native_image_sha256=native_registry.inventory()['image_sha256'],offset=offset,limit=limit,
            corpus={k:v for k,v in native_registry.coverage().items() if k!='nodes_in_unique_files'},
            next_offset=end if end<len(selected) else None,classes=page,
            scope='specific native factory path, not an exhaustive registry; registration_found=false means not observed in this path; registration alone does not prove 1S asset occurrence')
    source=args.paths[0].resolve()
    if not source.exists():raise FileNotFoundError(str(source))
    if command in ('pack','patch','audit') and not source.is_dir():raise AgentError(2,'Input must be a directory')
    if command in ('extract','info','verify') and not source.is_file():raise AgentError(2,'Input must be a file')
    if dry and command in ('info','verify','fields','sample'):raise AgentError(2,'dry-run applies only to commands that write output')
    if command in ('info','verify'):
        raw=source.read_bytes();document=scene.parse(raw,layout)
        verified=command=='verify'
        if verified and scene.encode(document)!=raw:raise AgentError(6,'Roundtrip mismatch')
        import format_schema
        streams=document['keyframe_streams'];gaps={}
        for stream in streams:
            if stream['mode'] not in format_schema.NATIVE_MODES[stream['kind']]:
                key=(stream['kind'],stream['mode']);gaps[key]=gaps.get(key,0)+1
        summary=dict(streams=len(streams),records=sum(s['count'] for s in streams if s['mode'] in scene.KEYFRAME_LAYOUTS[s['kind']]),
                     native_mode_gaps=[dict(kind=k,mode=m,streams=n) for (k,m),n in sorted(gaps.items())],
                     evidence_scope='keyframe dispatch in the preserved client only; not a game-loader compatibility verdict')
        return command,dict(input=str(source),bytes=len(raw),sha256=sha(raw),layout=document['layout'],objects=len(document['nodes']),classes=sorted({n['cls'] for n in document['nodes']}),roundtrip_verified=verified,keyframes=summary)
    if command=='sample':
        import animation
        document,source_hash,_=load_source(source)
        # Workspace metadata is an index, not the serialization authority.
        # Rebuild it from the current tape rather than trusting stale nodes.
        document=scene.parse(scene.encode(document),document['layout'])
        result=animation.sample_document(document,args.path,times)
        return command,dict(input=str(source),source_sha256=source_hash,**result)
    if command=='fields':
        doc,source_hash,_=load_source(source,validate=False)
        containers=track_container_paths(doc)
        selected=[s for s in doc['segments'] if s['path'].startswith(prefix) and (args.path is None or s['path']==args.path)]
        page=[]
        for s in selected[offset:offset+limit]:
            item={k:s[k] for k in ('path','type','offset')}
            item['editable']=editable(s,containers)
            if 'count' in s:item['count']=s['count']
            if 'value' in s:
                value=s['value'];item['value']=value
                if not full and isinstance(value,(list,str)) and len(value)>(8 if isinstance(value,list) else 256):
                    item['value']=value[:8] if isinstance(value,list) else value[:256]
                    item.update(truncated=True,value_length=len(value))
            else:item['bytes']=len(s['raw'])//2
            page.append(item)
        end=offset+len(page)
        return command,dict(input=str(source),source_sha256=source_hash,total=len(selected),offset=offset,limit=limit,next_offset=end if end<len(selected) else None,fields=page)
    target=args.paths[-1].resolve()
    if target==source or (source.is_dir() and target.is_relative_to(source)):
        raise AgentError(2,'Output must be outside the input workspace/directory')
    if command=='extract':
        result=write_operation(target,dry,lambda staged: slop1s.extract(source,staged,layout=layout))
    elif command=='pack':
        result=write_operation(target,dry,lambda staged: slop1s.pack(source,staged))
    elif command=='patch':
        result=write_operation(target,dry,lambda staged:patch(source,args.paths[1].resolve(),staged))
    else:
        if not source.is_dir():raise AgentError(2,'Audit input must be a directory')
        def audit(staged):
            report,ok=slop1s.audit_directory(source,staged)
            return dict(passed=report['passed'],failed=report['failed'],total=report['total'],audit_passed=ok)
        result=write_operation(target,dry,audit)
        if not result['audit_passed']:
            return command,result,6,'Audit contains unsupported/invalid files or no matching files'
    return command,result


def main(argv):
    command=next((a for a in argv if not a.startswith('-')),'schema')
    if command=='schema' and '--version' in argv:
        command='version'
    result=None;error=None;code=0
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            response=execute(argv)
        command,result=response[:2]
        if len(response)>2:code=response[2];error=dict(code=ERRORS[code],message=response[3])
    except Exception as exception:
        if isinstance(exception,AgentError):code=exception.code
        elif isinstance(exception,FileNotFoundError):code=3
        elif isinstance(exception,FileExistsError):code=4
        elif isinstance(exception,(scene.FormatError,json.JSONDecodeError,UnicodeError)):code=5
        elif isinstance(exception,OSError):code=7
        elif isinstance(exception,(ValueError,KeyError,TypeError,struct.error,OverflowError,RecursionError)):code=6
        else:code=6
        error=dict(code=ERRORS[code],message=str(exception))
    print(json.dumps(dict(schema_version='1.0',tool='Slop1s',version=VERSION,command=command,ok=code==0,result=result,error=error),ensure_ascii=True,allow_nan=False))
    return code
