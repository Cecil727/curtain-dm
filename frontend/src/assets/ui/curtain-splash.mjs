// 《帷幕》A 类开屏：确认版画面组件。播放时钟与应用就绪状态由调用方管理。
// 固定字标仅含成品图像，发行包不内嵌字体文件。
const TITLE_ART = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAgoAAADhCAYAAACp3Z09AAA5R0lEQVR42u2ddZhVVduH7wEUERR9TVBRsTFfsTsQFcVCTBALAwMVu7sbuwsbW1+7xRYQOxELFEEMpOf741nzMYxz5px9zl5rx/nd1zUXMJyz195r17Oe+D01tbW1CCGEEDljCWCkpqFymmkKhBBC5IxVgBFAJ02FDAUhhBDlsxZwHrAr0DJHx3Uo0AY4U6e4cmoUehBCiKpkD+A2YDb371+AC4CrgckZPq75gG+Budy/twCe1+mmKjwKNTpdQggRC/2Bu+oZCQALApcAnwDbZvjYTqlnJOAMnzl0yqvDUOis0yWEEBUvuC4CLm9i8dUReBwYDLTL2PGtDvRr8LtlnQEkqsBQWFrGQkksBRytaRBCNKAlcE+E58NOwMfA7hk5vtbA3czqJamjnzseUQXJjMfplBVlTWB/TYMQoh7zAs9hSYtRv3cnsF7Kj6+5M4KWa+IzdwD/1aWQf0OhJ7CpThvFPC8dmTVGJ4SgqvUEhgAbVvASvsut2NPKtUD3EjwOj7vno8h5eeQtWFaraJxlMNdbV02FEFVPZ+AtYPkKt7Mk6S01vAToW+JnFwFecscjcmwoLIEl2bTU6SvoUQA4QFMhRFWzFfAKsBDxVUqsmLJjPAs4KuJ3OgBvYImPZLgEVIZCETYGHkYlL00ZCl2BVTUdQlQlfTA3e+uY8wAuSNExXgCcXOZ32wGvAjtn8NzOBhwvQ6E0tgaeAebXM+H/mQurha7jMk2JEFXHMZiQUgsP294mBSvx2YCbgGOpvEriAeAaoFWGzm8P4HAC5lpkXcJ5I+BdYA09GwALy9RnU2AvTYsQVJNGwoWexxmQ4DEuDrwA7BfjNg/G+kJ0IRsloGcDswPny1CIntF7EuYaq2Y6NPK7m2O+qYQQ6aMFcCthNFR2AtoSPtx8J/Ap5VdvUER/5jlM6rl7it+NF7t9BasC3ECGApFcUWcD7wHrVPHDYrECD5CbgEtlSAmRS+bAErz7BBxv6wDjzO8Mn8+Bl4Fe+A8RbA48BnyBJW/OnaLzvCNwUIPfXUGA9gZZagq1GyaoUYxaLOZ0DPBPlT0wzgVOaOL/33A328iU7O9CwLqYCMqSWH5Fa2AaMB74DCvteq4Kz6UQlJiX9BiwSeBxb8RfZdU67iW9E+ZiT5KJwP2YZ3YIMCOh/ZgH+IrGqx12B+6VoRDNUKjjU6w72rAqemjc6QyBpvgTOBW4yr2Qk3iw9XHnZp0SreG/MK/IBcBoyvOcNQem6r0icsR8wNMkk6P1DrA28YZOdgKOTLFXeKyb7+OBHwOPfambm8Z43/c10CzHN9EKwNvAaSmwSgmY6FPKi/oyTMN9TxrXRceTu/IE4AdgoPMklOoyawMc4Yy/vcsYewbRpWuFSDOLAK8lmMjdPuYkzKOBK1MeOp4f66p5jpt/Aibt96dpUa2VZSiUz+zA6cAHpF+rPJShQL2OancBo7A41zbAnJ72a3m3AjmXymJ+82AJW1eXkW+xCzOTgITIMh2dkbBCgvvQJsZt1WIZ/O2x5PS1gX0wV3samIqVUXZzxsLeAT0Kc2M9Koq9q/dX6IGyQg+NXYx3Y26jH3L48GgOTK4wYXEUFov7BJgATMFc/Z9XsM1VgBeJX0nsHqA3ML3Ezz/oVi499J4RGWZFLGcn6fbPE5zh7nuhN5BkVWYfwfQavkxo/Hvcu68Yk4FOwDcyFCozFKiXnHIVVmbya868CSM9bft/WLbtKKJ7rN7DX8e2UhOq2rq5aev2ZbjeN4Js9m14BgulPYnFy4e6F+qSwA5utdssJ4YC9TL7D0/Ai9AfazaVFEdjuhil8qi7BlDooXLmdBbit1iCSF46iS3pWQXzZaJrxu/jua1rX+CUEj53hHuo1VA4IUgIUq4Xsz2W8Lewu7fuw8r4PsLkmvdzhkJtzo79KLfgCMl+CRsJXYguqLQ90E8ehXg8CjSS6PY/LA70hPM4ZJG9sfi9Ty4EjqN0bYsvI+ZNlMs17mEymcY13T9nZtvtSVgZ5p9694icEnUlmnaPAsD6wOuBxropQjdKH6yOdbgsJ59rMqbI+6Y8CsTuVdnGWee/YjXJR2EJNXNlWL7ZBz0jfHbPQEYCzor+GNi3wcOrgzufczWovuimy17kmIvd4idPvIGFWQgQckiynfayWEip3KTvlsBTxOzJlaHAv8IS3bH+5m8BfwBjgO+xePgaVW4oLEbpyZKHBD7+pbBEzPHAb8BPWF5CY+dsM13qIuecnsNjeizQGN8ndHyrYW3BF6BycaZniVHeWYZCcT7BpDP7Ej5ORsSSKQLoyZeiu7BqwkbVf7CQQ00TSWFC5Jn3c3hMrwYY40WSy0l4Bcs/ISbNh5exHK6K3/MyFCia9bpZyg0EAiQz1vEzFuOnBM2Cap8rIZJkeg6P6YsAY7xJ+ND3aVg1y9weSubPxEIZC8hQiJ/JwHaYUlhtRoSl2gcYZ2iE7Ns001aXuBCZ46cAY4wOeDzrYf0jTvf8Lt4Ca2WwiQyFeDnLWWFkqDQyxLkcUsJnFsREYUi5OJUQIlvMwH9zuPGeF3RLYb1unsMSNNcmnOT2C8B5WMIjUWPOYlY+xsoAs0QoaeKXKa2MSYg0cS/q9YEHr1xtDo/rn5xX+B2PaXH0j7IYlkfh35xA9roMhjAU/sCabFFCImMWViZCCFGNLIuVz76CKTkWtQNkKMzK25jCGTIU/sXzlNaWeoUMzFdD9+IyuvSFEFXGRsDDwAjM49ZMhkJpXJbR/Q7xonuS0rUW0s7XzCrA9CjV04pcCCHq0wkLz70LLCpDoWnGAINlKFCo82aphsLCZEPlrY7umBekt24BIQTVqblxKKbl8IOSGSnahnhaBve7Bf5VGd90hhSB+9T74n5mbf4Cpo9/K8pfyCNnAtdV2TG/FGicrSlNWyUungBae9z+tsDfMW+zBtNImB8ru98uBdfHOGAQ1tfiQ1U9RDMUyGjXyNk8j/Ew0bTG08xwTJ4brEKjq/v78ljZ0q26FcijuuonVXS8/w041hyELSWflpLqrnK5Gdgc62jbjfBe/QnAOZhG0GRU9UDUkpghGd335QKM8VAM2/gLa1YyCMu4/TGh+Tqt3t9PbCDzfA7Z8IgIQZGmUKE4hPx5n3wvoF/AQp5rMGsY1DdPY2HWi6IYCTIUmMW1PkWGQqN8AHxTocX/EJbkuA3Qy1nSi2FKYc8HvlEeZaYnZiv+3ZL6RN0OIsPsTtimZ13IV++U1YErIrwb565Q6XYDZ2xNxq+c99FYmOhnyoxvizDtS7NqKDxAZa7B57DeD9MbSZB8xf10w7pztvdcEnlAvX9fUOBhcCTmlhut20JkjIWByxMY92y3CMhLfk8/rHTwSeAr4HdMW2curOHcf4CVgYWwcOUfzAy7lvPCvwbzaD/koQ/NH+75+wwVJsIJ+CjD+75CygyFicwaD+tTQoOap4CVgLsbWeUTU1xzZ2a2j90R6EnhmOvewPm6LUSGmB0rcVswgbG3cguCfsDnOZnPldwPTeQ6bdVgQXEuMKDM8YYB62Jh2bhyTH5x+zhU3SPj4VsP2wylULg8fstmviZ6skwdZ1C6q2s8lg08iPjdbn2Y2T52UeD6It85CjWOEtlgDvcyeBjYOMH92MwtuAYBa+V8zl9zcz26waL7gAoXOmPcduNopz0K2DAub7kMBbx1Jbs9wMtmfveDR438qPzu/vwec6kRsbV3L6yHem1MSaq7Ok9F3c18H8Vbri4gj4JIMS0x6d0Hgd/cKrQb6SjV3gNTuP0Y6JtDIbPHsUqpCQ1+vyaWCH1Ghdv/0y2YPqSyKp/1iLEttwwF41fiDwesCuzreb9X9CyydF+ZVjGUkVnLrDHPrhUacCOx8sfBDbqCrlfi9w/Ckn+EIHDjnv2Bx4C7nKFbP0Tc0d1b1wE9gDlJrwjcjs7wnzvG7SaZdH4b1lCpMd2IPd2fa7njpsISxq3cM4wyQhgbEnNVmQwFI27BkL3cn8cArTJqKLxeL6ZPRJfXn1i9MBX2lljJeSWmE63h00As2ai+260XcFzEfbiVZGK+onq5FEvs7e5ePvdiLv1N3f9/AxwOLOJWno+QLqG4b91zr73zctzCzGS/NC7qiFByuk+Bue6G5WfUcQkWEqqEn912J0b4zqdugTXOh/Uq4i1NaY7FxMHK7frhN+HGF/dU8KAYF/ECp4m8hUMwD831zAxrUCDkcY377OGYbkMdW7gHVk3E8RdyD20hQnA41v6XRiqbXsA8Ys3q5d487lavS2JeuDEJ7vsHWHb90u6lOtbTOF8kcGzHOuOnMdo5T0NNAxG8k2IY91OsCosSlRa7+TKkamprM9NSfLcKXl6lSGzGRW/gjnr//g1r6zkOP0k1G3jY7lS3IijnZl/Xnacl8JPZvS6wGjAfloPwq/McDC1QnrUFpp1QiWfnaLdKEMIXPZ33oFkJKql70LgXdHYsHHEE4RIK38aEykJ13T0U8xgSSAWyrzMECi0KX6DxJNJp7ln1Xgz7MRgLeTTFLkSvUEvUUGiPucymYDXyw6rIUGiOJZIs2+D312MxbzxoA8yDHz317mV+txXm5k/DSnxHLJFxDuJJTj3YGSdCxMmmWEJiywgSw8V6EnQBTsXi1T4Y4lbNLweeq0Ww2H2LAGq9uxYxgC5yi4hCfI6pL/5V4b7MC3xG4TDoUEwoCp+JM3GyijMMLsSEP4a6C6lTldzwBzZiJOCs0rgt/A6ejASwJKpKbrCkjYQa9xAbHJORABZOegf/uhWiuvgvlmcQpUfKJs6waF0kx2cjt9L8Lsb9HesWgusnYCSAJek95HmM37FYf1NGQo8iRgJYyOiGmBaETSnGXkWADNu4aOcmtmHp2cZYPf5BOb/hF8IENwrN820xvrR8Nn75E8u4ziod3EPy7JhDSmA5Ie9iSU1CVMrSmKx4OVUBG7rn7RwlCKathOXoEIME+kr1yo2T4iz8JXD+5Ob29SIL4tspXVJ7QAz7dSuNhzFG48/THruh0AaTu+xAYVGQa5t4kWadGmcItC1SMnlejGOuhr8umll0r//HXV+f4lfrvrV76D6A5UkIQZlyy89SWVXNppjAUbMSGrLth4Vv/6kg638bkk2YpJ6S7lWeEiXXK6LUu5BbSEVpdX0hpntRCTOwZNeGuQIXhHheN4tJZGNwiSvcE4heopYFTqI0Ra7+xOdZ6ZzCsENI5sLCPL2dRf2ju75C1ZXvjInK9NQ7T0Rkbix0EIeu/04RFmD3YWGLXyKOcQSW9Z+mXg4nY5UWcfEuFk75roQF8eJlvGfvxkJBVNi88GFmLaG8PsRkV5rMWLeS3otoghlrEl15Kq3JjL0xN1SUbRzvLEEqjNW1R6SBlzFFtpc1FYLilTv/I36v1/YRQoYrAS9RmqrrocDVKZ3LxbGwdqWevWewnIOmkkNnw0I9W1JZg6Yuziihgu6W79dbeF5JIBWwSjg/opFQd6PclRNpzx6UV59/foVhmHYyElLFJu7B+ykWXlrfQ36EIBchyjs8hcZujiDn/pF74RXTOjknxUYCbvW/PZZXVS53YhVef5ewIN6Syj1Jz2Flk1SgV/E0FgK6gYByoeXSHxOiKIeV3ao6yxwC3E/5ZTonUH6cbW09c1PJ8u66fh34gXyG2UT5XIKV3OGp78v5EV84+9F07f7JGZjTN5xh/iXl5V30wXRjaCK/7k5MuyIO2mK5KdtXsI1zMAnvSaTcUOiJSY1WwolY+UjWmBO4yb3km8VgbFwpQyF3zMDa0P6oqRDMFO060vMYe0d8pt5bYFX6Ff771MTJCCxH7mJK6wVRi3WIPaZI87kOzujfM+b9bYOVxN5BeSXur2MaDqTZUNjQWVjNYuiANjBjN/vqWHxpvxi3eRgWvojimVgPkVbuc56FbmQnMVTgXVX2wgDjNMcy46NwDOb9qm/k9ibe/gwh+NsdSycscXBGE6qzvYHLaDo8fjwmntfZ4z73xsKVvco83mBETWZcHlPkmjfGfeiKxW3SnMzYElM5O9ajItgLWM1tMa3u2bDuYj6aTe2L9WoghtIvn7W9X2O1yZ2wDo8bpuBBNdQZfW/ovSiYtYTx6YA5WWPd/RelkVovt/gDC48cnYN5XwYTwNsB67hZg5UR7gw81cRKvw/m+VmK8CGU44voNyRGFENhQeAt4inpoYFW+DopNhQ2wEINywVSHdvfPVia8ib4ehmtTNM1xKWyREwGRyGGM6uOxArA6ZgKXWjqVNNuSFn5mEielbF+LG0Dj7si0Uogm7lnytI5Px/DmFkxQCO5CNsmcK5oRFFzIFaGOT0tE9cign7/Yx6MBLB4+zrOCEkTzbEM9gEBu2wugpVO3eNePiMb+czGev7SWJe1Xd3L+mai1zmXQy1WFnssybW+FellUXcvJ/Hi+VjTTyGRutVSvo9d3M9ILA/uJsyDnHqPQg2m1reTrrOgTMHcgQPdCrq+xbm5PAoFb/h53Qu8u8fxf8HKgp/RZSoaYR7nSVhJUyEq5C+sNPNKyqvsIFQy44UyEkhKmGU/zF32Eda7YGv8tJXOE+OxuKSvttAfYglOMhJEofv2YRkJgvgqJA7FukeeS7z9gogr9HAA+UhsyTorulXKWkTrMkcVlycejUmcXky8CUdbU5nAiyDXgkq3YwJcQhBTNcctmPDV56QwR6FLylW5qoVnMK/OS1jMagtNCVEEbqYCV8SwrSFYP4+/NK2iABdhSdekpNpCUFKY6BKsMoKUhRyuctfUOFKazNgJy0tooesoMcZhoYdHmNkEaT9NS2SuxBLLjqGyZMnuMhIETeuhDCBd/UdEabyIdYPtmpL9+RjLQxtDiqseFgCeIHy27lnuhBVic/xJim5aIH/jmBK7QsbNz5ge/Gf1frc+CjuUy3HAYmWu9sZg4knjNI2Cwh0cL9c0ZJY/gO2wpk9bpKB/Rdc0GQmNGQot3Qp2yQT25YsiVvCiCVjfL2LldiHlTKdiyXifNfj9RrqfqaSUcW9MhCWK0to/7gEyUlMoKKxrMihgCbXww2S3kBiKSTcnwUTMc/lT2ian4cV9S4LywC1K0DVIggOxPuChuAp4B+kn+HgQ9Kb0RiozsEYw72jqRAGWxfRlvgFOwyTe27hnWTusu+xwTRNZCvf2S3D8A7G+FaTZUDi1QYesicBvhMvwTquhMA2TVh4baOV7eQHBqzV0HxOHMFOpXUsPZmZ+iBA0IqXe3f2sCJzpVqN/Y4p6o4GH3MLrKU1XZngSeCWhcVPbG6bOUNgFOAVTEtvbWcOtsdal82Kywv8kbCg0SzhudHkg+c5Rjfx+HcJpxVMFyY0vFfnMLQTs9S4yyVQsW/7NEtzJ22O9XEQ2uDqBcu4j0zwhzZwhsDCWl9ANqwMeXe8z07E4fZ8q9ShQrz+7b26icMdOQWxem/5N9GX4CWtBKwQxeiX3An7XVGSCRwnbPfNJElRdLNVQGO9WWT8U+ewD+O2Ml3ZD4TOsGsEX090FQ4EOmyK+a2yEM4gpEHKYoKkSMfMTJsUryIR8/msBx0u99zKqO/+eKjYUAN7Db/+Cvwv0LlhH927FzMmsWgqnYG7h+jzmfoTwwf2agszwek7HCmIovFXlhoJPCc23C/x+y5Qce9bZEcsqrqnX0vtKZi2F7K9pEh75SlOQGb4INM5YMhCSimoojMRvW+e0Gwpfe9x2oW6L3XTPxsJeWPvp+noUV2BuRrAunSM1TcLzS0Fkg28CjfNbFiajWRkKVtXsUfCZozCqQJOZLXXPEkdTrTrFtfpJuaOxcNpfwAWaJpGy561IjgkBezrk7sKdWuWGwhjPyU4NWRNYUPcscTTrqQs59MRKf+u4DLgbSTQL/yiESKa6NoZgEhnKAs/CvqThJvs98IW5te7XilmeWft1tMF0Q25lZhLpFZomEYDZA5cBCzJRYSFXWM4MhT8CW5Y76j6qmAvqeRPq2L/Bvz/RNAnCVN4IQQONDRkKOTMU/gloKCwNrKr7qCJ2wJo60Ugjn1U0PSIwrTUFgn/r58hQkKFAFBnP+vTUPVQRCwHXNPH/AzRFIjDzagpEFg2FLOUoNKsyN5EMhcoM4EFYzxKaKJd8HrhT0yUCGq8E7GmiPIXyaQkcpGlIn6GQBR2FGYHG6Qj8V5dn2ZwNbE5p0qmfo1bSIgyLBhzrdEyeX5THPDIUFHpIu6Gwsy7NstkXOKHEz86BtZJur2kTAVg24FgLaLqFDIV8o7BDeWwBXB/xO+2csTCHpk94Zq2AY3XSdKNKGBkKuaUjsIbun8jMhnXnKyectiZwo6ZQeKQNsG7A8dbUlGeCpWUoyFCgzJ4EIjq7U1kIoRdwrKZReGJjZ8yGYl1NeSZYDFhbhoIMhXJeWCIaCwMXx7Cd81ATLuGHXQOPtx7QStOeCU6XoSBDIQrrA0vpviGqiM19xJO81Qzr+7C8plXEyPxAD8KX922gqc8EWwF7R/j8HKHf3TIUUNghw8yHaSFsFOM22wKPAR00vSImTiWZpDV5x7LD9TRd0j0P1qPmXqAf4Srw1BSK9Al8qNqhdLbBEhDbedj2MsCHwKHAXZpqUQG7uOsoCY7A1GRPISMKgFR3w7CngYeBIVin4tmBFTDP0NruHXkZcKkEl6rXUOiOJF6JUPr1hOcx2mKqjdsBBwO/adpFRAYAF/LvpmQhOQHYEOgNjNQpIe0CiD2bWDDenJT0vEIP6aG37hOilEISUNPiY9TJU0RbHd6EJdim4Rm7AdZOfRedmszyAHAACcly19TW1qalz/kQLJmvqYnypVhYk4E+77UJr0wEPAgcBozWVAgK93MYXORZRoLPkPcIHN/OKM1Jj57N08D2wBT1eshGU6gkb/CDiK46KIhdWnsL4AzgCj1wRQM2wapm2qV0/2qQEFPWeA3YKUkjQaGHbDAD2A9rYCSSpy2WTDQY1akLCzPs4FZ9L6bYSBDZ4wNgWywhFRkKMhQKMRVTHLxV90zq2AFz466nqahqat2zq7mmQsTIp8CWwB/EGzpXeWTO+AtzOT0XcMy7iCe7f25gH4/7ORYYRHoaeC0GvIyVNInqM+YfdD9LYaWQfTEhMCHKYSQW4hxb4ue3xxrbUQ3JjF8AyzXx/88AXaskmfFHrFxyaOCxVwY+imE7SwDfetzP4cBqep4I0isEdrgzGv6Tgv2ZBrwCTCrx81umbBFZ9374MvCYc9C0CJIPRmPlrF9F+M4bWP7Uz/IoVI9H4X2sdv8nPW+FyCS/AacBlwAnYsJHLUnGK3kpcF2El8h6mJhZmpgAdAG+J3xo/teAxt44txiOYiQs587Z7j6FmJpJcIm0ld9tKCNBiFzwB3A81jvkgcBj3+NeIqdFXGmmsSld/wSMBLBE8ucDGnXdgBERv1en+nmwz3ekkhnTw6WYIMo/CCHIWcx5FyznyHcey5/AbsAeZS44uqZs7u4Gbk9w/GcDjDEJyzN4O+L35gX6uL8v7c65DIWcP0wGkpyYkxDCPw9j8uMPe9r+x0BnrJsqZfY4SVP32i8x/ZgkeRS/GgbTsBbkL5bx3WOAuZi1XXVLGQpCCJFtxmEtp08hXsGuN7CwZSUJf/1SNE9/Y7Lpfya8H2PxV1FQi7WXfqyM73bAEmbr0xE4VoaCEEKQC+2FszEtjkkxbO9xrJxufAXbaIf1EkgL+2AekjRwraftHkL5Zd7X0HgJ7glYubYMBSGEyAGPY2XQEyvcRg8qz206FZgzJfNyBuGTP5viZay8lJi7epZrgOxP4cqUVo14GqrKUKjmXg9CiHzyvDMWplJes6CeZX63PkthMvFp4H5nKKSNE2Pc1vnupxyWBi6nuKeiozwKQgiRH14ken7A21gVxeQYxj+TsK3baSLPog/pTOoegrUOJ4YwxgmU31fkboqrfrYC7ozznEpHQQghkucmLO5cCt9iomxxlFKvgon1JM1n7pgmpfgcHVWh4uzdzNQ9oMy8hDUjCGcNzKOhUMwYkKEghMgzxwDfFPnMZCwJ8peYxjyXAE2FivATsDVWEZJm/sQqMf6gvFySPpRf6XII0cNDBwIn5dFQaCFDQQhRpUzEEtWa4jjgw5jGW5/k5ZrHYyJPIzNyjoZjIZ8oCagvYYJb08occ0fgijK/ezbmCZGhIIQQOeElt/psjBHAlTGOdTbJayV0Iz1lkKXyArA68C6l9+4pN6TSBZPjruT9d0mlyZgyFIQQgtTFwv9u5PenE1+iXxdgkwSPcZJ7gb6V0XP0OZYHcByFQxFjsaqUv8ocozsmxhSH2uI5WLVEcxkKQgiRfb7i3wp732NywnFQA5yX4PFNwbQfXsz4eZoGXIhJX1/sDIM6PgU2ovzkx76Y1Hcr4m2u9TTWBl2GghBCZJxrgVfr/ft6YHpM2+4JrJHQcU3Fehs8laNz9QuWiLqIm9fNgdWcsRCVNsBtwA2e3nldgA+AdWQoCFGcLfGgYCYE8ck893N/TiWeGn4wN/b5JLcC3w1/vROSZgqWk/BimY2kegDDmNkR0hcdnBF6bKk2QAtkKIjq5EBgceJNDhOCmLtBPobF88fEmP+wZIJGwkM6rf/PnO4Z1BXYC0uQDMVswAVYWeq+FAmRyFAQ1cgc7uZsDawFvKMpqbrVetbYNeNz3gJ4UJde6tgE+Ag4C0t2nJR1wSX1ehBxsVM9GdRTNR1CCKrbs3Ee1qL8eKC9chSEgKPr/b0b0ElTIoSochZ1BsMPmJe1qwwFUa10Af7LrKVix2lahBACsJbaBwHPKkdBVCM1WCyuIb2wBirvaYqqgp5Vcpx7YPK/oRkLHEn6GjwdD3Qu8H83AM8F2o9mmLt/USxHqltK3m8j3Rzdp2RGUc3sS+P1w82w6of1yWaim4hGNSTVLQLcnMC4fwBbYWWCaeNHrF10Y7QFBid0/3d2z5/1EpqXUVgviasp0LY8K6EHJTKKSpmXptXo1iV6dzYhSKnn7FZg7sDj/gNsm1IjAeBN4F4KV5VckdB+ve8WKb2B3wOO+xdwMNARuLSQkZAlQ0HeBFEp1wALFPnMpSRTYy4EMSfrbkF4saGdgNdSPjfHOYOmMQ4DTkhw3+4CVgJeDjDWt5h39TpKUPyUoSCqgb6Y2Esx5gLukAdLZJgNgXMDjzkD2BPrI5B2RmF9GWiieVJ3kg2PbIFJePtiGLA2Ebp2pu2B2EyGgoiZFYnmUtwAOEnTJshmedsDgXPPZrjn9vwZmqcL3AuZAmGbO4AlSLbZVD/+3RgsDt4GNgV+zXKvB2QoiBhZAOu4F7UD2+lYQpYQWaE1Jve8UMAxJzKzquKqDN0zfwMnNvH/82C5DEkn+1+ElSnGlWD5Htbj5vesd4+UoSCIUW3scWApyvNs3Y3yFUR2no/3Mqs+iG9GAxs746RuH+7DYuxZ4C6snXch1naeh6S5nng8nCMwAaUJxOjqR6EHkWFmx3q5r01lVRIPu9WFEKS8JfW2Acf7BEuEa6g7MjfWPrpDBuZshluxU6SB1pOE9dI0xnlU1j30N2A7YHzcL2YSaiIlQ0HEYSQ8UF9+tAJWxURY5tW0ipRyFpasG4rnsXr/7wr8/2LAS8AKGZi725o4DupJvI8IbIg1xsFlCkJNA3bBxJQIZSg0T8hQSIvno5WeS6Q93PCIs57jYg33cJSxIEhhGeTJAce7EWtLXMx93RF4Fxjg7sm0MqWAUiuN5Do9jpVYz0FyCY57EjEJETgCeNHXi5km2vOSQC5CWjwKHfVsSi0Luhtiaw/bXh2rD19M0yxSwsEUd50To5v+aOAA98KixOTKi7HqgqNInwpwfa/CJxHm/F2SayL3K3BIhM/fgKktEtpQaFXlOgoH6fmUStbF1M3Wxm+Z5VtYOEKIJNkvrhdACfwJbA9cUub353Hf/QTYPYVh5OlEK0NcCcvNOCSh/X2A0iTI38IEpEjCUJjL8yTMlmJDYVUZCqSxJOw8t9pfNMB47YE3sCZSQiTBIVgIoIYw6n3rAU/EsK1lsEqiz9wxtE7RnD5JNLGoVlg56FPumRCafjQd/pmA5SVMCdGEqTHmw38iWhoNhRaYG6dFzh9CS8f4QsVzLsLRmEuzXQLGyZ2YaMlR5ZYbCVEGJwFnBxrrJazL5m8enjFXYeqRg4BbUtK1tT+WtDh7hO9sDXyEdcq8nbAhiEuBMyicu/J9nAPW1NZG0nLYDhOwwaPUbmNlIMsDn+K3iUpTXAgc4/nkL0nxzFR1NkwXv2BtWW/VVAjPXIwlB4bgKvfyKzUfoTaGcsu7MR2GrxKc43NoWoipKZ5zK/1Q+z835vH5D//WS1gNyyshqdCDb/dumxR6FA4NYCQIMptAeYt7SCyu6RD4qQS7MZCR8A/QB4ttTwt4jJ0wT8mXwFDgVCwnKDRnA9+U+d0tnHfhPKxlNQHaeV9UwKCcEaocEc+u6aYevGkxFFq6SR+oZ5UoQhdnyR9B4TwbIcp5Bt0H7B9grK+xVsd3JHzMq2Eu9Y+wpkWnEU6T4R8qy0NriXkYv3XeCd/9LwYC4+r9e7Cv89esjMxvnyyVsKFQg4U5jnXW7QA9qwSlJ/pe5h5wfUlXspbIHm2BZ4CdA4z1MNDZrebTRCes78onzmi4BBNAauNxzOcwLyEVqrqe6AyGi/CnVPk3ludRZ+T09/ZijJCj0AIY69mtMgZz4U7m36I373oc93NMI2IBkhMIUY5CvpiA5fS8qqkQEVkEy8L33TdhklsMXVPhdmoTEB96B0uCHOGM809jTCyexxkm7WMswXwcy7972v07LlYBhjvjZr80GAo9KK1+s1JOxtw2NGjQ8VbOHw5pMBTWiylptIO7eH3xEbBhBs7pVGf1C1EqKzhPgm9xr3exfIQ47vc0LGD+xPIDbsa6I1ZaGrg1Vv7oYzF8PxZSepN48gnewSqwXk/aUKhxD+dOgVqXrgCMavACe0OGgvcbcmV3nitlCczt5ovhWCxTiDyxGRZnnieAFHO/GBMWa1PQFOs0ossbU4KyYV/PHTgfxXQqXnTvvnLogUnXTydwb4WGdA8oWzknFndpnsF22EIIUQ77Ym5pn0ZCLRY7PyBwVQMeM/97OKPnVw/bPwpL8vTFwsCBWFhiHPAsVmG3ekRBrcE+jYRSX8CLEE4utI4NgMsJl8w4Sc8pIUQC1ADnYy5znxUzk4E9MPd8Hvgey117yOMYf2EqrNMCVbhsgWn2vI/lAz7ijJXOgZQ4yzYUOmJxmkVJRr/gIjdBNQEarJCC/uhCiOqhjVsNHud5nHFYCe+9OZm3ccBWWGWab95KYKEMJqRU12PjPeAnZ0zu6LnqI5KhMJ+7eEdgWZUk2Eb1UfxXItyGqZElyW8IIaqFZYC33YPfJ99gTdNez8m8TQW2pfSOj5WyPR6rCYgWptgX86CMxXIaTgc2D1Gp17B3weZYjGTzFPU16I65mHxzJJbMt3ECx/gpyo4XolrohkkWtw2wGt4OP/H7pLgQqxbwTStMqfFIEnb703iYYlP3AxYaed/NyzD384kzqmI3FDpisZB5U9j8qF2g2tyeWNlQaDnewXp2CpF7WrhV4AmESdDeOWdGwpeBmmLtCFyAeX2ycl2t7X7qmOKMheHAF1gPii/dn38SU3nkcpgQx17OeiHBuP2DWBvhgYGaQq2GlWKGEl6ajElj/0DyZUgqjxTCDx2dF2HtgGPuiCXE+aY2YBjgMY8ehF2wPhedyX8zu6+xsNS39f78HhOtGk+DKooWTSgVHoAJH50H7J7AwdyHaX5/CmwScNxhmBDJ/YFcTleXaCQIIbLJHlit/9yBx90Uq9HPAx9jra8XdIu4Yj+tSvxc3WfnxdR5qZJmdgtiuSuFFug/uzm/Gbi/VMGlrphIR4cABzEUOJxZk282cRdJyDbTp2FuQjyX+HTCynCQR0EeBZEr5sY8oXtpKkTGmAHc467fYaXGyZ4FVsWvG2sS1n1vjZRk6J6B33Ki6UDvCEaCECI7bOgMWhkJIms85xaNvbDKnMlREmp+x2JeJ3hY2Q53BsIVKdMT2MdNFJ56Wryia1KIXDEbFq59GfOsCZEV6tpsd6VB+Wk5mbfnY0kfk2PauTuxBJ+PUzhxk7AEmu9i3u5dbh6FEPmhk1tYHC/ZeZExRmE9la6nBB2FUnkQy4x8FGhN+ZmypwNnUl4OQSjGANtglRBx1D0/SzoEPIQQxCZcNwA4i2SrxArxJjDE4/YHeN7/37GkOjx2zV23iq/fdzG9jdGUKLgUhRcwF8XTwFxlfP8QLBOYjGTc7uiOdfYKtvMSsBOVt0AVQpAahcXbU/6iedZzYvaAAKq1R+NX1G9Qme+xrPMoVpUzMY7ukYUYgmluRxVwOCaikZAGZayXsLLJcvMzHsJ6nEuBUQhy0czpcCy/al1NR6Z5HAsbvVtlxz0IE+WaGFeb6WLGwtaUnr1/BXBxRif2XqB/Gd8biKk+TtY9KUTmWQ541T3LWmk6csEPWA+JavH2Xo9V5EyLq810KbxRorEwxHkTotI8RRM8ENNYoERZ6MPdj7pDCkHmJZiPw0TZNtB0kEfFwh5V8Ky+G+uYPCOuNtNReL2IsfAHVi0xNSZBpCQ5q4TkoB+x1q4Ddf8JkXlWxSoazqd6FPyqkScwccG88hpW9l8bR5vpSoyFbQrsxGnu5UkODIVaZ3kOp/GSymuw9tzSSRAi28yJNQh6D1g9xu1+Ky9jark2p8f1PbADZYRXfHSJfBUTG9m03u8+Aq4ivnbYaWA01jxkRywRZgrWXON5YJzuNSEyz1bO6F+SeN3b57jtroUl0v1HU50qhmO9DtqRL0nmPuW+m3y9gG9qYCicS4lJEySTo9CcBt2yKF2G+UHdV0LkioWBy4DdYtzmV1gY8iZmZpkPAfYE/qcpTx3vYGJ7eeEyKuiX5Es9bDAz+6CPAh6I4UXu21AQQlQ3zbGqps9jMhImYoljWwLLAlc2Uor2NDBCU08atXPywhgq1NHwZShMBm5wf7+mQm8CmH46nvXZhV4SK2oaqpYNgA+Ay6msHfTvWBn1Llgr3z0xwaOmksfe1/Snju9ydCynUWHzwWaeywj/xvoaEENZEp4TlkR1swvQV9NQdbQDbsNyq1Yp4/vTMInks7GOkfMDu2Ne1L8j5C2IdPFTgDFuxX9C6ygs3JXaF/AYTGToR9K/4m/DzFCJqE5vwqnuIX8cEsaqBloCRwInufufCOGEIe7nDffnXzFUUYl0MTbAGKe6l/iNWEI8noSVppPylXpcSTq+65bb6r6oavYGlnd/3w3T7hf5ZQfgEqBjiZ//AksEewYLI0iGPf/8GWicIcBqwFHAyRGN1mJMjcObkNayw0Irfp8sqPuCaq6TP6Pevw+ToZBbOgMXMWtFVkN+BoZi+QrvAG8hb2M18kfAsaZiWh13AucBvYlHO+g9YgprZcVQ8L3iX0j3RdVyFLBIg5fJOu4FIfJBB0y7YM96D+BpwIeY2uLHwCdY9cHYBPZP/SLSx1SSyYvog1XHFDNoS+FFYtQuzwK+X+QddV9UJQsCxzby+8NkKOSGBTAV1aHAC26F9S3wNelpACRDIX1MS3Ds94HNgG7Ow7BKmdt5rNoMhaU8b39Z3RdVyRk03oN+Z+AUTGlTZJtfMbEZUh7+wnNLbJEdQ6GOpzCdjZ7O09CF0hP7P8VCZ7HQLAMnbDZgDfzHLkV1sTyFyyFnx0qXJMQlQtBe5d+CwtLL9znvwkLAflhSbTFD5tI4d6JZRjKU2wbwKCihsbq4qIghsFHcN5sQBVjM8/Zba4ojM1cK92k8cAvWg2QhrFrrUf6t9vkxpg1SVYbCfgHGqMGaO4nqoDewbQmfOxw4QtMlPNIMWNTzGItomiNzSMr3bxxWnbUDMB+wHdZ3aCywR9yhk2YZ6N62ZaCx+svVXBWszkx58VK4FMuWFwJP3kzfOjFLa5qJWiVzXIb2dxLWhbSn8zR86MOaJcU1z3cFHG8FTIRFkGsX76MRH8w1mBtvB02fyGh+1LKk05VOisPdZDingWowFNoBZwKvYS6VkPTHktgW1b1CHsvknivz3LbAEoq20TSKmFkrwBgtsJwbUdpcHalpSKeh0At4BEvC+AErTWuVoJzvKOAjt/rcXZdJ5lkYeB5YroJtzI61T99N0ylipGugcRQ+o+SS6SU0Dek0FD7DhFAWSck+1WChiOaYMAspKRMVlKXB8Qbli5bQoJHQPVgr4haaWlEhSzCzx4hveiipsSj7AMdrGtJrKLwHHOAu5KOBCQnuyxTgancTb0uMohUyFILT3V1bHT2EqF5BISpRGYcGHGt20i88FdfCYFeiJXDOAVwI3JyRSsCqNRTq+BtLKFwe69IWmoeBZdwN/D2q680qbYGrsNDRPJ7GWA8YVmKZpRAN6QMMCDxmT9Jf9lcpX2Nhxlvc368H9nKGQ4sG775VgROBL4FjCK9gOQUZChUxGiuNvDzQeBOxPImdsPyEamyMRU46QR6KhbIOCXDjz4eVJQ1Eev2CSC7uGxMa+0rMa5tnfnPvjy8xT/Xt7u9TMEnv0VhJ4TCsWdiiCVUn/E6GMjzTSi2Wffo3cJLHccZi2ezvUN2NsQCWJB6hDt+x0JaY16nGvayXxHTQuwPzkowLuStwIPCy3oOiAPO4F3XvhBeHF2GSwKdg+Tt5ZCImQnQvM8X0aoD5U7J/32TJo1BTW1ubhf28CT8KjdPdCyYLD/c9CasrIcpjsFuxjdRUiHoG+GFYb5E2Kdu3NzE3/WBMIrjcRR2ewwnlikY1x3RQeqVs3u/EQiIo9BAf/Tyt+E/L0ApwGT1vM0EPLPRxE7CipqNqqcGa2b3nVo9HptBIAFgXC4P8AlxM/qp5prsX8nUp26+nUDIjPpI+evHv5heV8AxwbobO1Wp69maGlpgH7CNgEKbjIKqLWmckbOFewJNTup9/OY/CRpgnbFpOz8XB7jykZc4fk6Hgh7rMVGJqqNEngMssztXJBnr2ZorfsYzqvljylKhOxrvn1rKYuzktz5wfsTLf9s6ofbOCZ1NWOAbzIifN3TEvemUoNOAa4OkYtnMkMCZDx70e4eWsBWVnM1+HaTecl7UHgvDGKMwF3hl4McH9GOlW1x2xxMo/qdx7FmKhFBdnAkcl7N24PGsXb1aSGWnQC2JEBS/OZwnXkZKUJ3NSoL772YzMS2ssi7kTsDGmaZCkQTUUOIj0V9CI5NkGc4WHUmacgFU5XEu84YV5KD8JMoqRtXjM2+zrDPrQi+UHgF1kKIRhN0xKNyqTMWnmbzN0rK2xRKM5A433FpbglEXmcKu2051BSUChsFOBK7DkKSEosTy9n1vl+tRJGYSJO43x1ML6S/zr6vi4n3cH7giYwDkdWAlLdkahB//ci6lvReXqjBkJACcENBIA1gHOyuh1MQm4wa3SbiFc9nIn4FIZCSIi0zD3//JYUzw85CFshiWCj/HYcI2Mis3dg1UphUo0vS6LRkKWPQpg5YIjKD1GNgHTAf+NbGnBX5lQwtDJWIx9BtmlL+ZqbY6fSpzjyGC8UaSWPZyh25p4qrp6YYJyvu+xGwijuvqPp213weTe5/SsFrkslkiPPAoErYK4JMLnL8qQkbAS8AQmDZxUVvHZWNLVqhm+Rm4EdvaggPYdVoUiI0EQczb8+lQm1lXrjPytAxgJAKsHmpsOHrf9PKas6rMZ4RFZNRKy7lEAc0l9TfEEtomYnvf4FB/LcsDmWKLLRikrO3oF66z2NKaVnjV2wdyMcRjGw9xDWCWPAo/u/JfdMyGqkdDX3auh+Arz1Ppme/xrD6yOeWLilnl+HJOTRt0jk2EC5h4vxl0pNhKucMfxGZZDsXEKa5M3xpJ+xrjV9KUZu07ux0piK+UFZ8TJSBB4Tt7bBPgi4vf2D2wkrBbISAArEffNB+5Z93OM23wU69qZabLuUQDLdP+KphsRrYLlM6SRNbCSup7A3KQ7UfANLJF0EP7ihT4ZiOV9lMOrWEe6fxAiDMsCb1Naq/RLCN8V8h6sAo1ATZSWJoxg1VJYOGIJKtf96U8O1C7zYCiAKW5dWOD/3ncvYzLQInlHTAxk9RTt18/ABVjCUtZfks0x92W3iN97H8se/0PvLhGYrYEni3gZXwM2JWzVTS9MaTIkBxOuZ8OizlhYjvLKpQ8nXOUVCj2UxvVNPMQfITttUQdhym07YOI9JNzT/QhMwe2KnKykpwO7Ap8SrcSsm4wEkRD/wwTXaKLE8qCARsLswElYR8bQXInpToTQPfgBCzN+SPTEyNXyZCTkyaMApnI2gMbjaMMz2n1uB6xaYynCvkyvwwSExpFPVsVcusVKa6diMcs3ESI55nbGbfsCL8/+HseeH0sWX8a9OHd3q+0k+QjzcA4FfnKLmF88GUvzOmNt7SKfe8k9q/+XxwswT4bCZliyWX1+wTKIs3yQs2OJeCcBc3keazgm4Tyc/HM45ilpigFkL3FT5JODME0QGlQ5LI3F732xIKbvsBfw3xTOy3BMifURz3lwB2N6C+3cvE/AcuPed8bBqDxffHkyFObCKhuaN1Bw3J38lEyd727YGg9ehAuAM4hfcyDNPEnhfIW3sUzrGQiRPLNhlVEdmVUVdBvCJl5fEagCgSJloE+6fXlelwbKUYjAn5hLigaZ6uSoZGpvTGL5LeLNRdjKeSymVNn134/Gcy+mYvXoMhJEWpjaiAfsxMD78B4mCLWLW02H5h8sLLoc0F1GggyFcnm9yL/zwDvOot8vhhf7MCx5slpvuO+Ac2k8OXaEHg8iZdxRz7AdQXIhwgew/iZnECaJshaL/y+OhQC+1KUgQ6ESXmNWMaaPcnrearGs2u5YtQRl6gJs7F6W1cxFDR48kwoYD0Ikze/Aw8yshiBhD8fpwIb4zZH4EdgSOJZsqsLKUEi5ofBexpMYS+FZLMY+iegdD7dCJX9gneOOr/fva4lXmU2IOHksJYZCHW9iFQFv46cz6yrAczrtMhTi5Cdmxs7erZJz+Aqm6jg9gjHVAykM1udhzPtUi6k3CpFWnnaGbJrCqmOxqrPHiVfaflvyW6ItQyEFL85qMhTAOk2eVMLnRmDNSSbp0qdhKOdsLFfjW02HIN39bdqTPlngiVin1jhW/9dgYm+1Ot2oPNITvbGkn4WxJkZVcy6xttCbNPGA6Yx12xSNG82dq8zAFCJu2mCdLztTfu7UpqjiSIaCZxbDYvcrVOH5XI3C0s87MTMRSggh8Kj5MgxYiOjeklVRgrVCDwH4nmR0yNPAMGBII7+/RUaCEIJwmi+9iR466CcjQYZCSK6u4nN6SyMy1sfoUhdCBOQ5TO21VO52PwKFHgRBYoSjgdbu37tjUtZCCBGSllg10dJFPjcKK4OcoClDHgURhL+A+9zfP5CRIIQgOY2SwyhecbSXjAQZCiI8N7s/b9JUCCFIVvehqc6OtzGzpF2g0IMIy1BgcyRYIoRIlhUxDZeGXW/HYw2eJM2MPAoiGXrJSBBCpICPgcGN/P5UGQnIoyCEEEIAKwEf1vMq/Ap0QCqxyKMghBBCWPXDC8xawi4jQYaCEEIIQf3OrGDVEFdrOlDoQQghhKhHC0x5cQjW8VZk6MQJIYQQvpkGXIkJLAnkURBCCCEaMiewFFYuKWQoCCGEEP9+7xC9YZRIkP8D5ZVTS/v4y9gAAAAASUVORK5CYII=';
const loadedTitleArt = new WeakMap();
export function mountCurtainSplash(host) {
  const doc = host.ownerDocument;
  if (!loadedTitleArt.has(doc)) {
    const image = doc.createElement('img');
    image.src = TITLE_ART;
    loadedTitleArt.set(doc, image.decode());
  }
  const ready = loadedTitleArt.get(doc);
  const loadingBarWidth = 180;
  const layer = doc.createElement('div');
  layer.style.cssText = 'position:absolute;inset:0;display:block;overflow:hidden;pointer-events:none';
  const root = layer.attachShadow({mode:'open'});
  root.innerHTML = `<style>  #stage{background:radial-gradient(ellipse at 50% 43%,#281912 0%,#1a100f 29%,#0c080a 73%,#070507 100%);overflow:hidden;cursor:pointer}
  #stage[hidden]{display:none}
  .hero,.drape{position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none}
  #stage[data-theme=modern]{background:#f5f5f7}
  #stage[data-theme=modern] .classical{display:none}
  #stage:not([data-theme=modern]) .modern{display:none}
  #stage[data-theme=modern] #main-title{fill:#1d1d1f}
  #stage[data-theme=modern] #subtitle,#stage[data-theme=modern] #waiting{fill:#56565f}
  #stage[data-theme=modern] #divider{stroke:#0071e3}
  #stage[data-theme=modern] #loading-track,#stage[data-theme=modern] #loading-fill{fill:#0071e3}
#stage{position:absolute;inset:0;cursor:inherit;pointer-events:none;font:14px Segoe UI,Microsoft YaHei,sans-serif}</style>
    <div id="stage" data-theme="classical" aria-label="点击跳过开屏">
      <svg class="hero" viewBox="0 0 1280 800" aria-hidden="true">
        <defs>
          <linearGradient id="gold" x1="12%" y1="2%" x2="81%" y2="100%"><stop stop-color="#f1d58f"/><stop offset=".5" stop-color="#c99e55"/><stop offset="1" stop-color="#9c672f"/></linearGradient>
          <linearGradient id="facet-wash" x1="6%" y1="5%" x2="100%" y2="96%"><stop stop-color="#f8dfa6"/><stop offset=".48" stop-color="#d4a75c"/><stop offset="1" stop-color="#8c5b30"/></linearGradient>
          <radialGradient id="halo"><stop stop-color="#ffe5ae" stop-opacity=".57"/><stop offset=".22" stop-color="#e7ac60" stop-opacity=".26"/><stop offset="1" stop-color="#d28631" stop-opacity="0"/></radialGradient>
          <linearGradient id="knife"><stop stop-color="#c7863d" stop-opacity="0"/><stop offset=".35" stop-color="#dca860" stop-opacity=".74"/><stop offset=".5" stop-color="#fff4d5"/><stop offset=".65" stop-color="#dca860" stop-opacity=".74"/><stop offset="1" stop-color="#c7863d" stop-opacity="0"/></linearGradient>
          <linearGradient id="specular" x2="100%" y2="0%"><stop stop-color="#fff5d6" stop-opacity="0"/><stop offset=".5" stop-color="#fff5d6" stop-opacity=".82"/><stop offset="1" stop-color="#fff5d6" stop-opacity="0"/></linearGradient>
          <path id="upper-shape"/>
          <path id="lower-shape"/>
          <path id="brow-shape"/>
          <clipPath id="shine-clip" clipPathUnits="userSpaceOnUse"><use href="#upper-shape"/><use href="#lower-shape"/><use href="#brow-shape"/><path id="shine-edges"/></clipPath>
        </defs>
        <g id="core" transform="translate(640 346) scale(.86) translate(-512 -512)">
          <circle id="aura" class="classical" cx="512" cy="512" r="142" fill="url(#halo)"/>
          <g id="faces" class="classical"/>
          <g id="edges" fill="none" stroke-linejoin="round"/>
          <g id="ink" class="classical" fill="url(#gold)"><use href="#upper-shape"/><use href="#lower-shape"/><use href="#brow-shape"/></g>
          <g class="modern" fill="none" stroke="#1d1d1f" stroke-width="3.3" stroke-linecap="round" stroke-dasharray="1 1">
            <path id="modern-upper" pathLength="1" d="M230 512C332 406 425 350 512 350S694 406 794 512"/>
            <path id="modern-lower" pathLength="1" d="M794 512C694 609 598 675 512 675S334 610 230 512"/>
            <path id="modern-brow" pathLength="1" d="M302 352Q512 259 722 352" stroke-width="2"/>
          </g>
          <g class="classical" clip-path="url(#shine-clip)"><rect id="shine" x="-52" y="-670" width="104" height="1340" fill="url(#specular)"/></g>
          <g id="star"><path id="star-cut" fill="#241610"/><path id="star-lit" fill="#fff3ce"/><circle id="star-point" cx="512" cy="512" r="3.1" fill="#fff9df"/></g>
        </g>
        <g id="lockup" text-anchor="middle">
          <g id="main-title" fill="#f2e8d5" aria-label="帷幕">
            <mask id="title-mask" maskUnits="userSpaceOnUse" x="574.0" y="520.25" width="130.5" height="56.25">
              <image href="${TITLE_ART}" x="574.0" y="520.25" width="130.5" height="56.25"/>
            </mask>
            <rect x="574.0" y="520.25" width="130.5" height="56.25" mask="url(#title-mask)"/>
          </g>
          <path id="divider" d="M451 608h63m252 0h63 M451 608l-4-3-4 3 4 3z M829 608l4-3 4 3-4 3z" stroke="#a87c48" stroke-opacity=".8" fill="none"/>
          <text id="subtitle" x="640" y="612" fill="#d9af73" font-family="Georgia, serif" font-size="12" letter-spacing="3.2">CURTAIN · DM COCKPIT</text>
        </g>
        <g id="waiting" fill="#d9bc97" text-anchor="middle" opacity="0">
          <text x="640" y="671" font-size="13" letter-spacing="2">正在唤醒奥术档案馆…</text>
          <rect id="loading-track" x="550" y="685" width="${loadingBarWidth}" height="4" rx="2" fill-opacity=".24"/>
          <rect id="loading-fill" x="550" y="685" width="0" height="4" rx="2" fill="url(#gold)"/>
        </g>
      </svg>
      <svg class="drape classical" viewBox="0 0 1280 800" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="cloth"><stop stop-color="#10070a"/><stop offset=".34" stop-color="#341316"/><stop offset=".7" stop-color="#230d11"/><stop offset="1" stop-color="#3e171a"/></linearGradient>
          <linearGradient id="fold"><stop stop-color="#080407" stop-opacity=".86"/><stop offset=".22" stop-color="#15070a" stop-opacity=".42"/><stop offset=".48" stop-color="#713339" stop-opacity=".7"/><stop offset=".62" stop-color="#552126" stop-opacity=".75"/><stop offset=".84" stop-color="#1a0b10" stop-opacity=".8"/><stop offset="1" stop-color="#080407" stop-opacity=".7"/></linearGradient>
          <linearGradient id="cloth-light" x1="0%" x2="12%" y1="0%" y2="100%"><stop stop-color="#10060b" stop-opacity=".47"/><stop offset=".34" stop-color="#6e2c24" stop-opacity=".16"/><stop offset=".6" stop-color="#13080c" stop-opacity=".03"/><stop offset="1" stop-color="#090408" stop-opacity=".83"/></linearGradient>
          <linearGradient id="hem" x1="0%" x2="0%" y1="0%" y2="100%"><stop stop-color="#624127"/><stop offset=".4" stop-color="#c99a56"/><stop offset=".65" stop-color="#8b5537"/><stop offset="1" stop-color="#342319"/></linearGradient>
          <linearGradient id="side-shadow"><stop stop-color="#070408" stop-opacity=".7"/><stop offset="1" stop-color="#070408" stop-opacity="0"/></linearGradient>
          <path id="cloth-shape"/>
          <path id="cloth-hem"/>
          <clipPath id="cloth-clip"><use href="#cloth-shape"/></clipPath>
          <g id="cloth-panel">
            <use href="#cloth-shape" fill="url(#cloth)"/>
            <g clip-path="url(#cloth-clip)">
              <g id="folds"/>
              <rect x="-4" y="-8" width="675" height="822" fill="url(#cloth-light)"/>
              <rect x="0" y="0" width="270" height="800" fill="url(#side-shadow)"/>
            </g>
            <use href="#cloth-hem" fill="none" stroke="#090508" stroke-opacity=".7" stroke-width="10"/>
            <use href="#cloth-hem" fill="none" stroke="url(#hem)" stroke-width="3.8"/>
            <use href="#cloth-hem" fill="none" stroke="#d6a662" stroke-opacity=".43" stroke-width=".9" stroke-dasharray="1.1 4.4"/>
          </g>
        </defs>
        <use id="left" href="#cloth-panel"/><use id="right" href="#cloth-panel"/>
      </svg>
      <svg class="hero classical" viewBox="0 0 1280 800" aria-hidden="true">
        <g id="spark-in-front" transform="translate(640 346)">
          <ellipse id="seam-halo" rx="74" ry="41" fill="url(#halo)"/>
          <rect id="beam" x="-424" y="-.725" width="848" height="1.45" fill="url(#knife)"/>
          <path id="seam-star" fill="#fff1ce"/>
        </g>
      </svg>
    </div>`;
  const $ = id => root.getElementById(id);
  const svg = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs, parent) => {
    const node = document.createElementNS(svg,tag);
    for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    parent.append(node);
    return node;
  };
  const clamp = (n,a=0,b=1) => Math.max(a,Math.min(b,n));
  const mix = (a,b,p) => a+(b-a)*p;
  const progress = (t,a,b) => clamp((t-a)/(b-a));
  const smooth = p => p*p*(3-2*p);
  const fade = (t,a,b) => smooth(progress(t,a,b));
  const bezier = (x,x1,y1,x2,y2) => {
    if (x<=0 || x>=1) return clamp(x);
    const sample = (t,a,b) => 3*(1-t)*(1-t)*t*a+3*(1-t)*t*t*b+t*t*t;
    let lo=0,hi=1;
    for(let i=0;i<14;i++){const mid=(lo+hi)/2; if(sample(mid,x1,x2)<x) lo=mid; else hi=mid;}
    return sample((lo+hi)/2,y1,y2);
  };
  const op=(id,value)=>$(id).setAttribute('opacity',clamp(value).toFixed(4));
  const attr=(id,key,value)=>$(id).setAttribute(key,value);
  const T={sparkPeak:180,sparkSet:250,beamIn:200,beamOpen:500,drapeIn:500,drapeOut:1300,
    diceIn:550,diceOut:1150,eyeIn:750,eyeOut:1350,shineIn:1350,shineOut:1850,titleIn:1450,titleOut:1950,
    titleHold:1000,classicalFade:380,modernEnd:900,modernFade:200,skipFade:200};
  T.classicalEnd=T.titleOut+T.titleHold;
  const v=[[512,405],[603,459],[603,565],[512,618],[421,565],[421,459],[512,448],[566,542],[458,542]];
  const faces=[[6,7,8],[0,1,6],[5,0,6],[1,7,6],[1,2,7],[2,3,7],[3,8,7],[3,4,8],[4,5,8],[5,6,8]];
  const drawEdges=[[6,7],[7,8],[8,6],[6,0],[6,1],[7,1],[7,2],[7,3],[8,3],[8,4],[8,5],[8,6],[6,5],[0,1],[1,2],[2,3],[3,4],[4,5],[5,0]];
  const edgeKeys=new Set();
  const segment=([a,b])=>'M'+v[a].join(' ')+'L'+v[b].join(' ');
  const outline=drawEdges.filter(([a,b])=>{
    const key=Math.min(a,b)+'-'+Math.max(a,b);
    if(edgeKeys.has(key))return false;
    edgeKeys.add(key);return true;
  });
  const faceNodes=faces.map((face,i)=>{
    const pts=face.map(j=>v[j].join(',')).join(' ');
    const g=el('g',{},$('faces'));
    el('polygon',{points:pts,fill:'url(#facet-wash)',stroke:'#251b15','stroke-width':4.7,'stroke-linejoin':'round'},g);
    el('polygon',{points:pts,fill:i===0?'#fff0bb':'#1c1517',opacity:[.39,.28,.25,.19,.44,.39,.13,.4,.43,.14][i]},g);
    const p=face.map(j=>v[j]);
    const c=p.reduce(([x,y],[a,b])=>[x+a/3,y+b/3],[0,0]);
    const inset=p.map(([x,y])=>mix(c[0],x,.83)+','+mix(c[1],y,.83)).join(' ');
    el('polygon',{points:inset,fill:'none',stroke:i===0?'#a2773a':'#efd28c','stroke-width':i===0?1.2:.85,opacity:i===0?.85:.32},g);
    return g;
  });
  const edgeNodes=outline.map(edge=>el('path',{d:segment(edge),pathLength:1,'stroke-width':2.15,'stroke-dasharray':'1 1'},$('edges')));
  // Narrow strips around the same edges mask the moving highlight.
  const edgeStrip=([a,b])=>{
    const [x,y]=v[a],[u,w]=v[b],d=Math.hypot(u-x,w-y),nx=-(w-y)*2.05/d,ny=(u-x)*2.05/d;
    return `M${x+nx} ${y+ny}L${u+nx} ${w+ny}L${u-nx} ${w-ny}L${x-nx} ${y-ny}Z`;
  };
  attr('shine-edges','d',outline.map(edgeStrip).join(' '));
  const starPath=(x,y,r)=>{
    const angles=Array.from({length:12},(_,i)=>i*Math.PI/6-Math.PI/2);
    return angles.map((a,i)=>{
      const k=i%2?.31:i%6===0?1:.88;
      return (i?'L':'M')+(x+r*k*Math.cos(a)).toFixed(2)+' '+(y+r*k*Math.sin(a)).toFixed(2);
    }).join('')+'Z';
  };
  attr('star-cut','d',starPath(512,512,26));
  attr('star-lit','d',starPath(512,512,24));
  attr('seam-star','d',starPath(0,0,18));
  for(let i=0;i<12;i++){
    const x=-68+i*57, y=Math.sin(i*1.72)*14;
    const w=66+Math.cos(i*2.15)*19;
    el('path',{d:`M${x} -16 C${x+7} 161 ${x-15} 421 ${x-32+y} 812 L${x+w-36+y} 812 C${x+w-4} 448 ${x+w+6} 180 ${x+w} -16Z`,fill:'url(#fold)',opacity:.51+(i%4)*.092},$('folds'));
  }
  function eyelid(p){
    const y=(a)=>512+(a-512)*p;
    attr('upper-shape','d',`M230 512C312 ${y(389)} 423 ${y(335)} 512 ${y(335)}C601 ${y(335)} 713 ${y(390)} 794 512C689 ${y(418)} 599 ${y(365)} 512 ${y(365)}C425 ${y(365)} 332 ${y(419)} 230 512Z`);
    attr('lower-shape','d',`M230 512C333 ${y(604)} 426 ${y(660)} 512 ${y(660)}C598 ${y(660)} 691 ${y(605)} 794 512C719 ${y(622)} 606 ${y(689)} 512 ${y(689)}C418 ${y(689)} 306 ${y(624)} 230 512Z`);
    attr('brow-shape','d',`M302 ${y(350)}Q512 ${y(244)} 722 ${y(350)}L719 ${y(356)}Q512 ${y(278)} 305 ${y(356)}Z`);
  }
  function drapes(p){
    const top=640-47*p, mid=640-22*p, end=640+27*p, dx=-(end-102.4)*p;
    const hem=`M${top} -5C${mid+4*p} 181 ${mid-15*p} 264 ${mid} 390C${mid+12*p} 525 ${end+18*p} 655 ${end} 805`;
    attr('cloth-hem','d',hem); attr('cloth-shape','d',hem+'H-8V-5Z');
    attr('left','transform',`translate(${dx} 0)`);
    attr('right','transform',`translate(${1280-dx} 0) scale(-1 1)`);
  }
  function renderScene(ms,{wait=false,waitMs=0,loadCompletion=0,opacity=1,push=1,modeOverride}={}){
    const {theme,reduced}=modeOverride,modern=theme==='modern';
    const end=modern?T.modernEnd:T.classicalEnd;
    const t=reduced?end:clamp(ms,0,end);
    $('stage').dataset.theme=theme;
    $('stage').hidden=opacity<=0;
    $('stage').style.opacity=opacity;
    attr('core','transform',`translate(640 346) scale(${.86*push}) translate(-512 -512)`);
    const breath=wait&&!reduced?.875+.125*Math.cos(waitMs*Math.PI*2/2400):1;
    const eyeP=modern?fade(t,140,640):bezier(progress(t,T.eyeIn,T.eyeOut),.25,.72,.34,1);
    eyelid(eyeP);
    op('ink',fade(eyeP,0,.19));
    if(modern){
      attr('modern-upper','stroke-dashoffset',1-fade(t,90,540));
      attr('modern-lower','stroke-dashoffset',1-fade(t,130,595));
      attr('modern-brow','stroke-dashoffset',1-fade(t,300,670));
    } else {
      drapes(bezier(progress(t,T.drapeIn,T.drapeOut),.22,1,.36,1));
      const spark=1.23*fade(t,0,T.sparkPeak)-.23*fade(t,T.sparkPeak,T.sparkSet);
      const front=fade(t,30,175)*(1-fade(t,500,850));
      op('spark-in-front',front);
      attr('seam-star','transform',`scale(${mix(.1,1,spark)})`);
      attr('beam','transform',`scale(${Math.max(.001,.65*bezier(progress(t,T.beamIn,T.beamOpen),.18,.74,.25,1))} 1)`);
      op('beam',fade(t,T.beamIn,315)*(1-fade(t,515,780)));
      op('seam-halo',.72*fade(t,45,230));
      const shine=progress(t,T.shineIn,T.shineOut);
      attr('shine','transform',`translate(${mix(86,937,shine)} 512) rotate(37)`);
      op('shine',Math.sin(Math.PI*shine)*.86);
      const pulse=Math.sin(Math.PI*progress(t,1300,1910));
      op('aura',(.36*pulse+.12*fade(t,570,990))*breath);
    }
    faceNodes.forEach((g,i)=>g.setAttribute('opacity',modern?0:fade(t,850+i*17,1245+i*5)));
    edgeNodes.forEach((node,i)=>{
      const start=modern?160+i*14:T.diceIn+i*21;
      const p=fade(t,start,start+(modern?220:225));
      node.setAttribute('stroke-dashoffset',1-p);
      node.setAttribute('stroke',modern?'#303038':'#e1ad61');
      node.setAttribute('opacity',(modern?.83:mix(.96,.58,fade(t,1190,1540)))*breath*(p>0?1:0));
    });
    const star=modern?fade(t,320,635):fade(t,360,650);
    attr('star-cut','fill',modern?'#0071e3':'#251610');
    op('star-cut',modern?star:fade(t,1060,1400));
    op('star-lit',modern?0:star*(1-fade(t,1090,1430)));
    op('star-point',modern?0:fade(t,1420,1770)*breath*.7);
    const title=modern?fade(t,475,855):fade(t,T.titleIn,T.titleOut);
    op('lockup',title);
    attr('lockup','transform',`translate(0 ${mix(7,0,title)})`);
    attr('main-title','transform',`translate(640 0) scale(${mix(0.91489,1,title)} 1) translate(-640 0)`);
    op('divider',modern?fade(t,620,900):title);
    attr('divider','pathLength',1);
    attr('divider','stroke-dasharray',modern?'1 1':'none');
    attr('divider','stroke-dashoffset',modern?1-fade(t,590,900):0);
    op('waiting',wait?(reduced?1:fade(waitMs,0,240)):0);
    // Estimate the wait without reporting completion before the backend is ready.
    const estimate = 0.12 + 0.8 * (1 - Math.exp(-waitMs / 6000));
    attr('loading-fill','width',loadingBarWidth * mix(estimate,1,loadCompletion));
  }

  const timings = Object.freeze({
    classical: Object.freeze({titleSettledMs:T.titleOut, holdMs:T.titleHold, revealMs:T.classicalEnd, dissolveMs:T.classicalFade}),
    modern: Object.freeze({revealMs:T.modernEnd, dissolveMs:T.modernFade}),
    skipMs:T.skipFade,
  });
  const draw = (timeMs, {theme='classical', reducedMotion=false, waitMs=null, exitProgress=0, skipped=false, backendReady=false}={}) => {
    const fadeOut=smooth(clamp(exitProgress));
    renderScene(timeMs,{
      opacity:1-fadeOut,
      push:theme==='classical'&&!reducedMotion&&!skipped?1+.04*fadeOut:1,
      loadCompletion:backendReady?(reducedMotion?1:fade(exitProgress,0,.55)):0,
      wait:waitMs!==null, waitMs:waitMs??0, modeOverride:{theme,reduced:reducedMotion},
    });
  };
  draw(0);
  host.append(layer);
  return {draw, timings, ready, dispose:() => layer.remove()};
}
