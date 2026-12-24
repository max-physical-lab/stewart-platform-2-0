import json,sys; sys.path.insert(0,'/home/user/stewart-platform-2-0')
from host.rules.dynamics import model_for
from core.rig import rig_of
json.dump({"v":model_for(rig_of()).crank_speed_max},open(sys.argv[1],'w'))
