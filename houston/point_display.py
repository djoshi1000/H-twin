"""Classic viewer binary layout."""
import numpy as np
RECORD=np.dtype([('position','<f4',(3,)),('rgb','u1',(3,)),('class','u1'),('valid','u1')])
