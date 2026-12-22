// xf-unsparse: every sparse .NNN part is a standalone image of the WHOLE partition (data chunks at their own offsets), so parts are overlaid, not appended. Non-sparse parts are copied through: Android sparse + Sony 0xCAC5 (LZ4 block) -> raw image, holes via seek.  xf-unsparse OUT IN1 [IN2..]
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
static int lz4(const uint8_t*s,size_t sn,uint8_t*d,size_t dn){size_t i=0,o=0;while(i<sn){uint8_t t=s[i++];size_t l=t>>4;if(l==15){uint8_t x;do{x=s[i++];l+=x;}while(x==255);}
 if(o+l>dn||i+l>sn)return -1;memcpy(d+o,s+i,l);o+=l;i+=l;if(i>=sn)break;size_t off=s[i]|s[i+1]<<8;i+=2;size_t m=t&15;if(m==15){uint8_t x;do{x=s[i++];m+=x;}while(x==255);}m+=4;
 if(off==0||off>o||o+m>dn)return -1;for(size_t k=0;k<m;k++){d[o]=d[o-off];o++;}}return o==dn?0:-1;}
int main(int c,char**v){FILE*out=fopen(v[1],"wb");if(!out)return 1;long long pos=0,end=0;
 for(int a=2;a<c;a++){FILE*f=fopen(v[a],"rb");if(!f){perror(v[a]);return 1;}uint32_t h[7];uint16_t hh[4];uint32_t magic;fread(&magic,4,1,f);fread(hh,2,4,f);
  uint32_t bs,tb,tc,cs;fread(&bs,4,1,f);fread(&tb,4,1,f);fread(&tc,4,1,f);fread(&cs,4,1,f);if(magic!=0xed26ff3a){/* not sparse: raw part, copy through */ rewind(f);uint8_t*b=malloc(1<<20);size_t g;fseeko(out,pos,SEEK_SET);while((g=fread(b,1,1<<20,f))>0){fwrite(b,1,g,out);pos+=g;}if(pos>end)end=pos;free(b);fclose(f);continue;}
  fseek(f,hh[2]-28,SEEK_CUR);pos=0;if((long long)tb*bs>end)end=(long long)tb*bs;
  for(uint32_t k=0;k<tc;k++){uint16_t t,r;uint32_t sz,tsz;fread(&t,2,1,f);fread(&r,2,1,f);fread(&sz,4,1,f);fread(&tsz,4,1,f);size_t n=(size_t)sz*bs;
   if(t==0xCAC1){uint8_t*b=malloc(n);fread(b,1,n,f);fseeko(out,pos,SEEK_SET);fwrite(b,1,n,out);free(b);pos+=n;}
   else if(t==0xCAC2){uint32_t p;fread(&p,4,1,f);uint8_t*b=malloc(n);for(size_t q=0;q<n;q+=4)memcpy(b+q,&p,4);fseeko(out,pos,SEEK_SET);if(p)fwrite(b,1,n,out);free(b);pos+=n;}
   else if(t==0xCAC3){pos+=n;}
   else if(t==0xCAC4){fseek(f,4,SEEK_CUR);}
   else if(t==0xCAC5){size_t cn=tsz-12;uint8_t*s=malloc(cn),*d=malloc(n);fread(s,1,cn,f);if(lz4(s,cn,d,n)){fprintf(stderr,"lz4 fail chunk %u\n",k);return 1;}fseeko(out,pos,SEEK_SET);fwrite(d,1,n,out);free(s);free(d);pos+=n;}
   else{fprintf(stderr,"bad chunk %x\n",t);return 1;}}
  fclose(f);}
 fflush(out);ftruncate(fileno(out),end);fclose(out);return 0;}
