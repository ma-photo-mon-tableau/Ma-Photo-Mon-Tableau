import os, io, uuid, json, hmac, hashlib
import logging
from datetime import datetime, timezone
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import boto3, stripe, requests
from botocore.client import Config
from PIL import Image, ImageOps, ImageFilter, ImageDraw, ImageFont
import numpy as np
from scipy import ndimage
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4, A3, landscape
from reportlab.lib.utils import ImageReader

APP_URL = os.getenv("APP_URL", "").rstrip("/")
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
EMAIL_FROM = os.getenv("EMAIL_FROM", "commandes@votredomaine.fr")
R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET = os.getenv("R2_BUCKET", "").strip()

stripe.api_key = STRIPE_SECRET_KEY
app = FastAPI(title="Ma Photo, Mon Tableau")
app.add_middleware(CORSMiddleware, allow_origins=[APP_URL] if APP_URL else [], allow_methods=["GET","POST"], allow_headers=["*"])

def storage():
    if not all([R2_ACCOUNT_ID,R2_ACCESS_KEY_ID,R2_SECRET_ACCESS_KEY,R2_BUCKET]):
        raise RuntimeError("Stockage R2 non configuré")
    return boto3.client("s3", endpoint_url=f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
        aws_access_key_id=R2_ACCESS_KEY_ID, aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4"), region_name="auto")

def get_price_id(fmt):
    key = "STRIPE_PRICE_A3" if fmt.startswith("A3") else "STRIPE_PRICE_A4"
    value = os.getenv(key)
    if not value: raise RuntimeError(f"{key} non configuré dans Stripe")
    return value

@app.get("/api/health")
def health():
    return {"ok": True, "service": "Ma Photo, Mon Tableau"}

@app.post("/api/checkout")
async def checkout(fullname: str=Form(...), email: str=Form(...), format: str=Form(...),
                   detail: str=Form(...), notes: str=Form(""), photo: UploadFile=File(...)):
    if not STRIPE_SECRET_KEY: raise HTTPException(503, "Paiement Stripe non configuré.")
    if not APP_URL: raise HTTPException(503, "Adresse du site non configurée.")
    if not fullname.strip() or "@" not in email: raise HTTPException(400, "Nom ou e-mail invalide.")
    if format not in ["A4 — 21 × 29,7 cm", "A3 — 29,7 × 42 cm"]: raise HTTPException(400, "Format invalide.")
    if detail not in ["Simple — moins de zones, plus facile", "Équilibré — bon niveau de détail", "Détaillé — rendu plus précis"]: raise HTTPException(400, "Niveau de détail invalide.")
    if photo.content_type not in ["image/jpeg","image/png","image/webp"]: raise HTTPException(400, "Format de photo non accepté.")
    data = await photo.read()
    if not data or len(data)>15*1024*1024: raise HTTPException(400, "Photo vide ou supérieure à 15 Mo.")
    order_id = str(uuid.uuid4())
    ext = {"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}[photo.content_type]
    photo_key = f"orders/{order_id}/source.{ext}"
    try:
        storage().put_object(Bucket=R2_BUCKET, Key=photo_key, Body=data, ContentType=photo.content_type)
        session = stripe.checkout.Session.create(
            mode="payment", payment_method_types=["card"], customer_email=email,
            line_items=[{"price":get_price_id(format),"quantity":1}],
            success_url=f"{APP_URL}/merci.html?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{APP_URL}/#commande",
            metadata={"order_id":order_id,"customer_name":fullname[:100],"customer_email":email,
                      "format":format,"detail":detail,"notes":notes[:450],"photo_key":photo_key})
        order={"order_id":order_id,"name":fullname,"email":email,"format":format,"detail":detail,
               "notes":notes,"photo_key":photo_key,"stripe_session":session.id,"status":"awaiting_payment",
               "created_at":datetime.now(timezone.utc).isoformat()}
        storage().put_object(Bucket=R2_BUCKET,Key=f"orders/{order_id}/order.json",
            Body=json.dumps(order,ensure_ascii=False).encode(),ContentType="application/json")
        return {"checkout_url":session.url}
    except Exception as e:
        logging.exception("Erreur lors de la création du checkout Stripe")
        try: storage().delete_object(Bucket=R2_BUCKET,Key=photo_key)
        except: pass
        raise HTTPException(502, "Impossible de préparer le paiement. Vérifiez la configuration du site.")

def make_paint_by_numbers(source_bytes, detail, fmt):
    im=Image.open(io.BytesIO(source_bytes)).convert("RGB")
    im=ImageOps.exif_transpose(im)
    im.thumbnail((1300,1300))
    # Palette size balances clarity and effort.
    ncolors = 8 if detail.startswith("Simple") else 14 if detail.startswith("Équilibré") else 20
    # Slight smoothing avoids noisy micro-regions before color quantization.
    smoothed=im.filter(ImageFilter.MedianFilter(size=3))
    quant=smoothed.quantize(colors=ncolors,method=Image.Quantize.MEDIANCUT)
    indexed=np.asarray(quant,dtype=np.int32)
    palette=quant.getpalette()[:ncolors*3]
    rgb=np.array([palette[i*3:i*3+3] for i in range(ncolors)],dtype=np.uint8)
    # Merge disconnected pixels into region IDs, then remove tiny islands.
    labels=np.zeros(indexed.shape,dtype=np.int32); next_id=1
    structure=np.ones((3,3),dtype=np.uint8)
    for color_idx in range(ncolors):
        components,count=ndimage.label(indexed==color_idx,structure=structure)
        for comp in range(1,count+1):
            mask=components==comp
            if int(mask.sum())<max(18,indexed.size//18000):
                continue
            labels[mask]=next_id; next_id+=1
    # Assign tiny leftovers to nearest nonzero label.
    if np.any(labels==0):
        _, inds=ndimage.distance_transform_edt(labels==0,return_indices=True)
        labels[labels==0]=labels[tuple(inds[:,labels==0])]
    # Renumber regions, cap region count by merging tiny components into neighbours.
    ids,counts=np.unique(labels,return_counts=True)
    min_area=max(30,indexed.size//10000)
    for rid,cnt in zip(ids,counts):
        if cnt<min_area:
            mask=labels==rid
            border=ndimage.binary_dilation(mask)&(~mask)
            neighbours=labels[border]
            neighbours=neighbours[neighbours!=0]
            if neighbours.size:
                vals,nums=np.unique(neighbours,return_counts=True)
                labels[mask]=vals[np.argmax(nums)]
    unique=np.unique(labels)
    mapping={old:i+1 for i,old in enumerate(unique)}
    for old,new in mapping.items(): labels[labels==old]=new
    # Recalculate palette color per merged region.
    region_colors={}
    for rid in np.unique(labels):
        pixels=np.asarray(im)[labels==rid]
        region_colors[int(rid)]=tuple(np.median(pixels,axis=0).astype(int).tolist())
    # Draw contours at every region boundary.
    boundary=np.zeros(labels.shape,dtype=bool)
    boundary[1:,:]|=labels[1:,:]!=labels[:-1,:]
    boundary[:-1,:]|=labels[:-1,:]!=labels[1:,:]
    boundary[:,1:]|=labels[:,1:]!=labels[:,:-1]
    boundary[:,:-1]|=labels[:,:-1]!=labels[:,1:]
    h,w=labels.shape
    scale=max(1,int(max(w,h)/1000))
    line=Image.new("RGB",(w,h),"white")
    pix=np.asarray(line).copy()
    pix[boundary]=[25,29,26]
    drawing=Image.fromarray(pix)
    draw=ImageDraw.Draw(drawing)
    try: font=ImageFont.truetype("DejaVuSans.ttf",max(10,int(min(w,h)/65)))
    except: font=ImageFont.load_default()
    # Number each region at its center of mass; omit only tiny regions.
    for rid in np.unique(labels):
        mask=labels==rid
        if int(mask.sum())<max(45,indexed.size//9000): continue
        cy,cx=ndimage.center_of_mass(mask)
        label=str(int(rid))
        box=draw.textbbox((0,0),label,font=font,stroke_width=0)
        tw,th=box[2]-box[0],box[3]-box[1]
        x,y=int(cx-tw/2),int(cy-th/2)
        draw.text((x,y),label,fill="#111111",font=font,stroke_width=0)
    # Palette: unique region numbers with consistent color swatches.
    palette_rows=[(rid,region_colors[int(rid)]) for rid in np.unique(labels)]
    return drawing, palette_rows

def build_pdf(source_bytes, detail, fmt):
    drawing, palette_rows=make_paint_by_numbers(source_bytes,detail,fmt)
    output=io.BytesIO()
    pagesize=landscape(A4 if fmt.startswith("A4") else A3)
    c=canvas.Canvas(output,pagesize=pagesize)
    W,H=pagesize; margin=24
    left_w=W*0.68; gap=18; right_x=margin+left_w+gap
    c.setFillColorRGB(.96,.95,.91); c.rect(0,0,W,H,fill=1,stroke=0)
    c.setFillColorRGB(.10,.24,.43); c.roundRect(margin,H-48,left_w,32,8,fill=1,stroke=0)
    c.setFillColorRGB(1,1,1); c.setFont("Helvetica-Bold",16); c.drawCentredString(margin+left_w/2,H-37,"MA PHOTO, MON TABLEAU")
    c.setFillColorRGB(.16,.18,.16); c.setFont("Helvetica",8); c.drawString(margin,H-61,"Dessin à peindre — chaque numéro correspond à une couleur du nuancier")
    img_buf=io.BytesIO(); drawing.save(img_buf,format="PNG"); img_buf.seek(0)
    maxw=left_w; maxh=H-105
    iw,ih=drawing.size; ratio=min(maxw/iw,maxh/ih)
    dw,dh=iw*ratio,ih*ratio
    c.drawImage(ImageReader(img_buf),margin+(left_w-dw)/2,margin+(maxh-dh)/2,dw,dh, preserveAspectRatio=True,mask="auto")
    c.setFillColorRGB(.10,.24,.43); c.roundRect(right_x,H-48,W-right_x-margin,32,8,fill=1,stroke=0)
    c.setFillColorRGB(1,1,1); c.setFont("Helvetica-Bold",13); c.drawCentredString((right_x+W-margin)/2,H-37,"CODE COULEUR")
    y=H-75
    c.setFillColorRGB(.15,.17,.15); c.setFont("Helvetica-Bold",8)
    c.drawString(right_x,y,"N°"); c.drawString(right_x+32,y,"Couleur")
    y-=17
    usable=H-125; row_h=min(25,usable/max(1,len(palette_rows)))
    for rid,color in palette_rows:
        if y<margin+8: break
        c.setFillColorRGB(color[0]/255,color[1]/255,color[2]/255)
        c.roundRect(right_x+30,y-4,38,14,3,fill=1,stroke=1)
        c.setFillColorRGB(.12,.13,.12); c.setFont("Helvetica-Bold",9); c.drawString(right_x,y,str(rid))
        c.setFont("Helvetica",8); c.drawString(right_x+76,y+1,f"Couleur {rid}")
        y-=row_h
    c.setFillColorRGB(.35,.38,.35); c.setFont("Helvetica",7)
    c.drawString(right_x,H-86,"Imprimez à taille réelle et peignez chaque zone")
    c.drawString(right_x,H-97,"avec la couleur portant le même numéro.")
    c.showPage(); c.save()
    return output.getvalue()

def send_pdf(email, name, order_id, pdf_bytes):
    if not RESEND_API_KEY: raise RuntimeError("Resend non configuré")
    payload={"from":EMAIL_FROM,"to":[email],"subject":"Votre tableau personnalisé est prêt !",
      "html":f"<p>Bonjour {name},</p><p>Votre tableau personnalisé est prêt. Vous trouverez votre PDF en pièce jointe.</p><p>Merci pour votre commande !<br>Ma Photo, Mon Tableau</p>",
      "attachments":[{"filename":f"ma-photo-mon-tableau-{order_id[:8]}.pdf",
                      "content":__import__("base64").b64encode(pdf_bytes).decode()}]}
    r=requests.post("https://api.resend.com/emails",headers={"Authorization":f"Bearer {RESEND_API_KEY}","Content-Type":"application/json"},json=payload,timeout=30)
    r.raise_for_status()

@app.post("/api/stripe-webhook")
async def stripe_webhook(request: Request):
    if not STRIPE_WEBHOOK_SECRET: raise HTTPException(503,"Webhook non configuré")
    raw=await request.body()
    sig=request.headers.get("stripe-signature","")
    try: event=stripe.Webhook.construct_event(raw,sig,STRIPE_WEBHOOK_SECRET)
    except Exception: raise HTTPException(400,"Signature Stripe invalide")
    if event["type"]=="checkout.session.completed":
        session=event["data"]["object"]
        if session.get("payment_status")=="paid":
            meta=session.get("metadata",{}); order_id=meta.get("order_id")
            if order_id:
                s3=storage(); key=f"orders/{order_id}/order.json"
                obj=s3.get_object(Bucket=R2_BUCKET,Key=key); order=json.loads(obj["Body"].read())
                if order.get("status")!="delivered":
                    photo=s3.get_object(Bucket=R2_BUCKET,Key=order["photo_key"])["Body"].read()
                    pdf=build_pdf(photo,order["detail"],order["format"])
                    pdf_key=f"orders/{order_id}/final.pdf"
                    s3.put_object(Bucket=R2_BUCKET,Key=pdf_key,Body=pdf,ContentType="application/pdf")
                    send_pdf(order["email"],order["name"],order_id,pdf)
                    order["status"]="delivered";order["delivered_at"]=datetime.now(timezone.utc).isoformat()
                    s3.put_object(Bucket=R2_BUCKET,Key=key,Body=json.dumps(order,ensure_ascii=False).encode(),ContentType="application/json")
    return {"received":True}

app.mount("/",StaticFiles(directory="public",html=True),name="public")
