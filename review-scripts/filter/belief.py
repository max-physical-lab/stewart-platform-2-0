# the bias needed in the units of the filter's own model (its belief k, not the ball's), per host ball
import math, numpy as np
from hw.ball import BALLS
from hw.ballsample import sample_ball
from core.units import G_MM
B=[sample_ball(s) for s in range(4000)]
for h in ("tennis","golf","pingpong"):
    g=G_MM/(1+BALLS[h].k)
    for lean in (0,1.8,3.5):
        L=math.sin(math.radians(lean)); st=np.array([g*(b.breakaway/b.radius+L) for b in B]); kin=np.array([g*(b.roll/b.radius+L) for b in B])
        print(h,lean,"static+lean max %.0f, over 600: %.1f %%; kinetic+lean max %.0f, over 600: %.1f %%"%(st.max(),100*(st>600).mean(),kin.max(),100*(kin>600).mean()))
    print("  tennis breakaway+lean 1.8:", round(g*(BALLS['tennis'].breakaway/BALLS['tennis'].radius+math.sin(math.radians(1.8)))), " slope that reaches 600 alone: %.2f deg"%math.degrees(math.asin(600/g)))
