'use strict';
const form=document.getElementById('publicRequest'),result=document.getElementById('publicResult');
form.addEventListener('submit',async ev=>{
  ev.preventDefault();const button=form.querySelector('button');button.disabled=true;
  try{
    const fields=Object.fromEntries(new FormData(form));const file=fields.photo;delete fields.photo;
    if(file?.size){if(file.size>5*1024*1024)throw new Error('Choose a photo up to 5 MB.');const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file)});fields.photo={mime:file.type,content};}
    const response=await fetch('/api/v1/public-request',{method:'POST',headers:{'Content-Type':'application/json','X-MARS-Request':'1'},body:JSON.stringify(fields)});
    const data=await response.json();if(!response.ok)throw new Error(data.error||'Submission failed.');
    form.hidden=true;result.textContent='Request #'+data.id+' submitted. Thank you.';
  }catch(err){result.textContent=err.message;button.disabled=false}
});
