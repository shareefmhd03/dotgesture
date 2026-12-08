import os

# numpy's maths library (OpenBLAS) otherwise sets aside a work area and a thread for every
# CPU core (20 here): ~600 MB of reserved memory and 19 idle threads. DotGesture only does
# tiny vector maths, which one thread handles just as fast. Must be set before numpy loads.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

from dotgesture.app import main

if __name__ == "__main__":
    main()
