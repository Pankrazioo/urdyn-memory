"""Experimental local reranker; existing ONNX/tokenizers, no automatic downloads."""
import hashlib,json,time
from pathlib import Path

MODEL_SHA256='c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9'
TOKENIZER_SHA256='d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66'


class CrossEncoder:
    def __init__(self,directory,max_tokens=256):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        directory=Path(directory);path=directory/'model.onnx'
        if hashlib.sha256(path.read_bytes()).hexdigest()!=MODEL_SHA256:raise ValueError('reranker artifact digest mismatch')
        if hashlib.sha256((directory/'tokenizer.json').read_bytes()).hexdigest()!=TOKENIZER_SHA256:raise ValueError('reranker tokenizer digest mismatch')
        self.tokenizer=Tokenizer.from_file(str(directory/'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=max_tokens,strategy='longest_first')
        self.tokenizer.enable_padding(pad_id=0,pad_token='[PAD]')
        options=ort.SessionOptions();options.intra_op_num_threads=1;options.inter_op_num_threads=1
        options.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
        self.session=ort.InferenceSession(str(path),sess_options=options,providers=['CPUExecutionProvider'])
        self.names={i.name for i in self.session.get_inputs()}
        if not self.names<={'input_ids','attention_mask','token_type_ids'}:raise ValueError('unexpected reranker input contract')

    def score(self,query,passages,batch_size=4):
        import numpy as np
        if len(passages)>256:raise ValueError('bounded reranker quota required')
        result=[]
        for start in range(0,len(passages),batch_size):
            encodings=self.tokenizer.encode_batch([(query,p) for p in passages[start:start+batch_size]])
            values={'input_ids':[e.ids for e in encodings],'attention_mask':[e.attention_mask for e in encodings],'token_type_ids':[e.type_ids for e in encodings]}
            inputs={name:np.array(values[name],dtype=np.int64) for name in self.names}
            output=np.asarray(self.session.run(None,inputs)[0]).reshape(-1)
            if len(output)!=len(encodings) or not np.isfinite(output).all():raise ValueError('invalid reranker logits')
            result.extend(map(float,output))
        return result



def candidate_indices(task,passages,cosine,limit):
    """Frozen32 union, then deterministic round-robin subquota; no gold/adjoining."""
    from .document_bm25 import scores
    from .document_candidates import fuse
    n=len(passages)
    order=lambda values:sorted(range(n),key=lambda i:(-float(values[i]),passages[i].key))
    channels=(order(scores(task,passages)),order(cosine),order([fuse(p) for p in passages]))
    if n<=32:available=list(range(n))
    else:
        available=[]
        for channel in (channels[0][:12],channels[1][:12],channels[2][:8],channels[0]):
            for i in channel:
                if i not in available and len(available)<32:available.append(i)
    if len(available)<=limit:return available
    admitted=set(available);chosen=[]
    for rank in range(n):
        for channel in channels:
            i=channel[rank]
            if i in admitted and i not in chosen and len(chosen)<limit:chosen.append(i)
        if len(chosen)>=limit:break
    return chosen


def append_features(matrix,indices,logits):
    """Exact float32 observations used in offline calibration, not admission."""
    import numpy as np
    values=np.array(logits,dtype=np.float32);extra=np.zeros((len(matrix),7))
    if len(indices):
        mean=float(values.mean());std=max(.1,float(values.std()));maximum=float(max(values))
        order=np.argsort(-values,kind='stable');rank=np.empty(len(values));rank[order]=1/(1+np.arange(len(values)))
        extra[indices,0]=1.;extra[indices,1]=values;extra[indices,2]=values-maximum
        extra[indices,3]=(values-mean)/std;extra[indices,4]=rank;extra[indices,5]=maximum;extra[indices,6]=mean
    return [[*row,*map(float,values)] for row,values in zip(matrix,extra)]
