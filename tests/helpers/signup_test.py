import urllib.request,urllib.parse
d=urllib.parse.urlencode({'fio':'t','email':'t49@example.test','company':'t49','password':'Secret123!','did':''}).encode()
r=urllib.request.urlopen(urllib.request.Request('http://localhost:8890/register',data=d,method='POST'))
print('signup',r.status)
