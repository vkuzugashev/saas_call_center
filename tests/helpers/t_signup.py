import urllib.request,urllib.parse
d=urllib.parse.urlencode({'fio':'t','email':'t22@example.test','company':'t22','password':'Secret123!','did':''}).encode()
r=urllib.request.urlopen(urllib.request.Request('http://localhost:8890/register',data=d,method='POST'))
print('register',r.status)
