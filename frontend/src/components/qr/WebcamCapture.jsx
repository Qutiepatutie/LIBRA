import { useRef, useEffect } from "react";
import Webcam from "react-webcam"

export default function WebcamCapture({ onScan, disabled = false }) {
     const webcamRef = useRef(null);

     const capture = () => {
        const imageSrc = webcamRef.current.getScreenshot();
        onScan(imageSrc);
     }
          
    useEffect(() => {
        if (disabled) return;
        
        const timer = setInterval(() => {
            capture();
        }, 150);
        return () => clearInterval(timer);
    });
     
     return (
        <Webcam
            audio={false}
            ref={webcamRef}
            screenshotFormat="image/jpeg"
             onClick={capture}
        />
     )
}
