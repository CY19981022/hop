# Carriers

Each module in shipping/carriers exposes `quote(parcel) -> Quote` (see shipping/api.py).
`rate(weight_kg)` remains as a legacy shim.

## Rate cards

### Alder

```
0.25 kg      480 cents
0.5 kg      510 cents
0.75 kg      540 cents
1 kg      570 cents
2 kg      690 cents
3 kg      810 cents
4 kg      930 cents
5 kg     1050 cents
6 kg     1170 cents
7 kg     1290 cents
8 kg     1410 cents
9 kg     1530 cents
10 kg     1650 cents
11 kg     1770 cents
12 kg     1890 cents
13 kg     2010 cents
14 kg     2130 cents
15 kg     2250 cents
16 kg     2370 cents
17 kg     2490 cents
18 kg     2610 cents
19 kg     2730 cents
20 kg     2850 cents
21 kg     3870 cents
22 kg     3990 cents
23 kg     4110 cents
24 kg     4230 cents
25 kg     4350 cents
26 kg     4470 cents
27 kg     4590 cents
28 kg     4710 cents
29 kg     4830 cents
30 kg     4950 cents
35 kg     5550 cents
40 kg     6150 cents
45 kg     6750 cents
50 kg     7350 cents
60 kg     8550 cents
70 kg     9750 cents
80 kg    10950 cents
```

### Birch

```
0.25 kg      570 cents
0.5 kg      599 cents
0.75 kg      629 cents
1 kg      659 cents
2 kg      778 cents
3 kg      896 cents
4 kg     1015 cents
5 kg     1134 cents
6 kg     1253 cents
7 kg     1372 cents
8 kg     1490 cents
9 kg     1609 cents
10 kg     1728 cents
11 kg     1847 cents
12 kg     1966 cents
13 kg     2084 cents
14 kg     2203 cents
15 kg     2322 cents
16 kg     2441 cents
17 kg     2560 cents
18 kg     2678 cents
19 kg     2797 cents
20 kg     2916 cents
21 kg     3035 cents
22 kg     3154 cents
23 kg     3272 cents
24 kg     3391 cents
25 kg     3510 cents
26 kg     3629 cents
27 kg     3748 cents
28 kg     3866 cents
29 kg     3985 cents
30 kg     4104 cents
35 kg     4698 cents
40 kg     5292 cents
45 kg     5886 cents
50 kg     6480 cents
60 kg     7668 cents
70 kg     8856 cents
80 kg    10044 cents
```

### Cedar

```
0.25 kg      700 cents
0.5 kg      700 cents
0.75 kg      700 cents
1 kg      700 cents
2 kg      700 cents
3 kg      750 cents
4 kg      900 cents
5 kg     1050 cents
6 kg     1200 cents
7 kg     1350 cents
8 kg     1500 cents
9 kg     1650 cents
10 kg     1800 cents
11 kg     1950 cents
12 kg     2100 cents
13 kg     2250 cents
14 kg     2400 cents
15 kg     2550 cents
16 kg     2700 cents
17 kg     2850 cents
18 kg     3000 cents
19 kg     3150 cents
20 kg     3300 cents
21 kg     3450 cents
22 kg     3600 cents
23 kg     3750 cents
24 kg     3900 cents
25 kg     4050 cents
26 kg     4200 cents
27 kg     4350 cents
28 kg     4500 cents
29 kg     4650 cents
30 kg     4800 cents
35 kg     5550 cents
40 kg     6300 cents
45 kg     7050 cents
50 kg     7800 cents
60 kg     9300 cents
70 kg    10800 cents
80 kg    12300 cents
```

### Dunlin

```
0.25 kg      451 cents
0.5 kg      482 cents
0.75 kg      514 cents
1 kg      545 cents
2 kg      670 cents
3 kg      795 cents
4 kg      920 cents
5 kg     1045 cents
6 kg     1170 cents
7 kg     1295 cents
8 kg     1420 cents
9 kg     1545 cents
10 kg     1670 cents
11 kg     1795 cents
12 kg     1920 cents
13 kg     2045 cents
14 kg     2170 cents
15 kg     2295 cents
16 kg     3020 cents
17 kg     3145 cents
18 kg     3270 cents
19 kg     3395 cents
20 kg     3520 cents
21 kg     3645 cents
22 kg     3770 cents
23 kg     3895 cents
24 kg     4020 cents
25 kg     4145 cents
26 kg     4270 cents
27 kg     4395 cents
28 kg     4520 cents
29 kg     4645 cents
30 kg     4770 cents
35 kg     5395 cents
40 kg     6020 cents
45 kg     6645 cents
50 kg     7270 cents
60 kg     8520 cents
70 kg     9770 cents
80 kg    11020 cents
```

### Egret

```
0.25 kg      465 cents
0.5 kg      504 cents
0.75 kg      543 cents
1 kg      582 cents
2 kg      739 cents
3 kg      896 cents
4 kg     1053 cents
5 kg     1210 cents
6 kg     1366 cents
7 kg     1523 cents
8 kg     1680 cents
9 kg     1837 cents
10 kg     1994 cents
11 kg     2150 cents
12 kg     2307 cents
13 kg     2464 cents
14 kg     2621 cents
15 kg     2778 cents
16 kg     2934 cents
17 kg     3091 cents
18 kg     3248 cents
19 kg     3405 cents
20 kg     3562 cents
21 kg     3718 cents
22 kg     3875 cents
23 kg     4032 cents
24 kg     4189 cents
25 kg     4346 cents
26 kg     4502 cents
27 kg     4659 cents
28 kg     4816 cents
29 kg     4973 cents
30 kg     5130 cents
35 kg     5914 cents
40 kg     6698 cents
45 kg     7482 cents
50 kg     8266 cents
60 kg     9834 cents
70 kg    11402 cents
80 kg    12970 cents
```

### Finch

```
0.25 kg      900 cents
0.5 kg      900 cents
0.75 kg      900 cents
1 kg      900 cents
2 kg      900 cents
3 kg      900 cents
4 kg      920 cents
5 kg     1020 cents
6 kg     1120 cents
7 kg     1220 cents
8 kg     1320 cents
9 kg     1420 cents
10 kg     1520 cents
11 kg     1620 cents
12 kg     1720 cents
13 kg     1820 cents
14 kg     1920 cents
15 kg     2020 cents
16 kg     2120 cents
17 kg     2220 cents
18 kg     2320 cents
19 kg     2420 cents
20 kg     2520 cents
21 kg     2620 cents
22 kg     2720 cents
23 kg     2820 cents
24 kg     2920 cents
25 kg     3020 cents
26 kg     3120 cents
27 kg     3220 cents
28 kg     3320 cents
29 kg     3420 cents
30 kg     3520 cents
35 kg     4020 cents
40 kg     4520 cents
45 kg     5020 cents
50 kg     5520 cents
60 kg     6520 cents
70 kg     7520 cents
80 kg     8520 cents
```

### Gannet

```
0.25 kg      634 cents
0.5 kg      658 cents
0.75 kg      681 cents
1 kg      705 cents
2 kg      800 cents
3 kg      895 cents
4 kg      990 cents
5 kg     1085 cents
6 kg     1180 cents
7 kg     1275 cents
8 kg     1370 cents
9 kg     1465 cents
10 kg     1560 cents
11 kg     1655 cents
12 kg     1750 cents
13 kg     1845 cents
14 kg     1940 cents
15 kg     2035 cents
16 kg     2130 cents
17 kg     2225 cents
18 kg     2320 cents
19 kg     2415 cents
20 kg     2510 cents
21 kg     2605 cents
22 kg     2700 cents
23 kg     2795 cents
24 kg     2890 cents
25 kg     2985 cents
26 kg     3080 cents
27 kg     3175 cents
28 kg     3270 cents
29 kg     3365 cents
30 kg     3460 cents
35 kg     5135 cents
40 kg     5610 cents
45 kg     6085 cents
50 kg     6560 cents
60 kg     7510 cents
70 kg     8460 cents
80 kg     9410 cents
```

### Heron

```
0.25 kg      402 cents
0.5 kg      436 cents
0.75 kg      470 cents
1 kg      504 cents
2 kg      640 cents
3 kg      777 cents
4 kg      914 cents
5 kg     1050 cents
6 kg     1186 cents
7 kg     1323 cents
8 kg     1460 cents
9 kg     1596 cents
10 kg     1732 cents
11 kg     1869 cents
12 kg     2006 cents
13 kg     2142 cents
14 kg     2278 cents
15 kg     2415 cents
16 kg     2552 cents
17 kg     2688 cents
18 kg     2824 cents
19 kg     2961 cents
20 kg     3098 cents
21 kg     3234 cents
22 kg     3370 cents
23 kg     3507 cents
24 kg     3644 cents
25 kg     3780 cents
26 kg     3916 cents
27 kg     4053 cents
28 kg     4190 cents
29 kg     4326 cents
30 kg     4462 cents
35 kg     5145 cents
40 kg     5828 cents
45 kg     6510 cents
50 kg     7192 cents
60 kg     8558 cents
70 kg     9922 cents
80 kg    11288 cents
```

### Ibis

```
0.25 kg      800 cents
0.5 kg      800 cents
0.75 kg      800 cents
1 kg      800 cents
2 kg      800 cents
3 kg      815 cents
4 kg      930 cents
5 kg     1045 cents
6 kg     1160 cents
7 kg     1275 cents
8 kg     1390 cents
9 kg     1505 cents
10 kg     1620 cents
11 kg     1735 cents
12 kg     1850 cents
13 kg     1965 cents
14 kg     2080 cents
15 kg     2195 cents
16 kg     2310 cents
17 kg     2425 cents
18 kg     2540 cents
19 kg     2655 cents
20 kg     2770 cents
21 kg     2885 cents
22 kg     3000 cents
23 kg     3115 cents
24 kg     3230 cents
25 kg     3345 cents
26 kg     3460 cents
27 kg     3575 cents
28 kg     3690 cents
29 kg     3805 cents
30 kg     3920 cents
35 kg     4495 cents
40 kg     5070 cents
45 kg     5645 cents
50 kg     6220 cents
60 kg     7370 cents
70 kg     8520 cents
80 kg     9670 cents
```

### Jay

```
0.25 kg      434 cents
0.5 kg      468 cents
0.75 kg      501 cents
1 kg      535 cents
2 kg      670 cents
3 kg      805 cents
4 kg      940 cents
5 kg     1075 cents
6 kg     1210 cents
7 kg     1345 cents
8 kg     1480 cents
9 kg     1615 cents
10 kg     1750 cents
11 kg     1885 cents
12 kg     2020 cents
13 kg     2155 cents
14 kg     2290 cents
15 kg     2425 cents
16 kg     2560 cents
17 kg     2695 cents
18 kg     2830 cents
19 kg     2965 cents
20 kg     3100 cents
21 kg     3235 cents
22 kg     3370 cents
23 kg     3505 cents
24 kg     3640 cents
25 kg     3775 cents
26 kg     4910 cents
27 kg     5045 cents
28 kg     5180 cents
29 kg     5315 cents
30 kg     5450 cents
35 kg     6125 cents
40 kg     6800 cents
45 kg     7475 cents
50 kg     8150 cents
60 kg     9500 cents
70 kg    10850 cents
80 kg    12200 cents
```
